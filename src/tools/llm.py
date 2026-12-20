"""Structured text routing for Cloudflare Workers AI and 9router."""

import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

import requests
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langchain_core.exceptions import OutputParserException
from openai import APIConnectionError, APIStatusError
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)
DOTENV_PATH = Path(__file__).resolve().parents[2] / ".env"
DEFAULT_CLOUDFLARE_CHAT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
T = TypeVar("T")
Model = TypeVar("Model", bound=BaseModel)


class StructuredOutputError(ValueError):
    """The provider replied but the result cannot be used by the next node."""


class CloudflareChatError(RuntimeError):
    """A Workers AI failure with a diagnostic safe to display in Studio."""


class TextRoutesExhausted(RuntimeError):
    """The configured text providers were tried without a usable reply."""


@dataclass(frozen=True)
class CloudflareChat:
    account_id: str
    model: str
    timeout: int
    token: str = field(repr=False)

    def invoke_structured(self, schema: type[Model], messages: list[tuple[str, str]]) -> Model:
        json_schema = schema.model_json_schema()
        output_instruction = "Return one JSON object matching this schema exactly:\n" + json.dumps(
            json_schema, ensure_ascii=False, separators=(",", ":"),
        )
        formats = [{"type": "json_object"}]
        if self.model == DEFAULT_CLOUDFLARE_CHAT_MODEL:
            formats.insert(0, {"type": "json_schema", "json_schema": json_schema})
        roles = {"human": "user", "ai": "assistant"}
        payload = [{"role": roles.get(role, role), "content": content} for role, content in messages]
        if payload and payload[0]["role"] == "system":
            payload[0]["content"] += "\n\n" + output_instruction
        else:
            payload.insert(0, {"role": "system", "content": output_instruction})
        try:
            for response_format in formats:
                with requests.post(
                    f"https://api.cloudflare.com/client/v4/accounts/{self.account_id}/ai/run/{self.model}",
                    headers={"Authorization": f"Bearer {self.token}"},
                    json={"messages": payload, "response_format": response_format,
                          "stream": False, "max_tokens": 4096},
                    timeout=(5, self.timeout), allow_redirects=False,
                ) as response:
                    if response_format["type"] == "json_schema" and response.status_code in {400, 422}:
                        logger.info("Cloudflare rejected schema mode for %s. Trying JSON object mode.", schema.__name__)
                        continue
                    if not response.ok:
                        raise CloudflareChatError(f"HTTP {response.status_code}")
                    body = response.json()
                    break
        except requests.RequestException as exc:
            raise CloudflareChatError(type(exc).__name__) from None
        except ValueError:
            raise StructuredOutputError("Cloudflare Workers AI returned invalid JSON.") from None

        result = body.get("result") if isinstance(body, dict) and body.get("success") is True else None
        content = result.get("response") if isinstance(result, dict) else None
        if not isinstance(content, (str, dict)):
            raise StructuredOutputError(f"Cloudflare Workers AI returned no structured {schema.__name__}.")
        try:
            return schema.model_validate_json(content if isinstance(content, str) else json.dumps(content))
        except ValidationError as exc:
            reasons = ", ".join(dict.fromkeys(error["type"] for error in exc.errors(
                include_input=False, include_context=False, include_url=False,
            )))
            raise StructuredOutputError(f"Cloudflare returned invalid {schema.__name__}: {reasons}.") from None


ChatClient = ChatOpenAI | CloudflareChat


def _cloudflare_chat(timeout: int) -> CloudflareChat | None:
    account = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    model = os.getenv("CLOUDFLARE_CHAT_MODEL", DEFAULT_CLOUDFLARE_CHAT_MODEL).strip()
    if token and re.fullmatch(r"[0-9a-fA-F]{32}", account) and re.fullmatch(r"@(cf|hf)/[\w.-]+/[\w.-]+", model):
        return CloudflareChat(account, model, timeout, token)
    return None


def cloudflare_chat_configured() -> bool:
    return _cloudflare_chat(60) is not None


def build_9router_client(*, model: str | None = None, timeout: int = 60, max_retries: int = 1) -> ChatOpenAI:
    load_dotenv(DOTENV_PATH)
    api_key = os.getenv("API_KEY")
    base_url = os.getenv("BASE_URL")
    if not (api_key and api_key.strip()) or not (base_url and base_url.strip()):
        raise ValueError("Set API_KEY and BASE_URL for 9router in .env.")

    try:
        return ChatOpenAI(
            api_key=api_key,
            base_url=base_url,
            model=model or os.getenv("MODEL_NAME", "gpt-4o-mini"),
            use_responses_api=False,
            timeout=timeout,
            max_retries=max_retries,
        )
    except Exception as exc:
        raise RuntimeError(f"Could not configure 9router ({type(exc).__name__}).") from None


def invoke_structured(client: ChatClient, schema: type[Model], messages: list[tuple[str, str]]) -> Model:
    if isinstance(client, CloudflareChat):
        return client.invoke_structured(schema, messages)
    try:
        response = client.with_structured_output(schema, method="function_calling").invoke(messages)
    except (ValidationError, OutputParserException):
        raise StructuredOutputError(f"9router returned invalid structured output for {schema.__name__}.") from None
    if not isinstance(response, schema):
        raise StructuredOutputError(f"9router returned no structured {schema.__name__}.")
    return response


def run_9router_request(
    stage: str, request: Callable[[ChatClient, bool], T], *, timeout: int = 60, fallback_timeout: int | None = None,
) -> T:
    """Try the configured chat routes in order, with a bounded attempt per route."""
    load_dotenv(DOTENV_PATH)
    primary = os.getenv("MODEL_NAME", "gpt-4o-mini").strip() or "gpt-4o-mini"
    alternates = [model.strip() for model in os.getenv("FALLBACK_MODELS", "").split(",") if model.strip()]
    models = list(dict.fromkeys((primary, *alternates)))
    failures: list[str] = []
    if cloudflare := _cloudflare_chat(min(timeout, fallback_timeout or timeout, 60)):
        try:
            result = request(cloudflare, True)
        except (CloudflareChatError, StructuredOutputError) as exc:
            reason = str(exc) if isinstance(exc, CloudflareChatError) else "invalid structured output"
            failures.append(f"Cloudflare {cloudflare.model}: {reason}")
            logger.warning("Cloudflare %s via %s failed (%s): %s. Trying 9router.", stage, cloudflare.model, reason, exc)
        else:
            logger.info("Cloudflare %s completed using %s.", stage, cloudflare.model)
            return result
    for index, model in enumerate(models):
        try:
            client = build_9router_client(
                model=model, timeout=fallback_timeout if index and fallback_timeout is not None else timeout,
                max_retries=0,
            )
            response = request(client, index > 0)
        except APIStatusError as exc:
            reason = f"HTTP {exc.status_code}"
            if exc.status_code in (401, 403):
                prefix = f"{' | '.join(failures)}. " if failures else ""
                raise RuntimeError(f"{prefix}9router {stage} rejected the connection ({reason}). "
                                   "Check API_KEY.") from None
            if exc.status_code < 500 and exc.status_code not in (400, 404, 408, 409, 422, 429):
                raise RuntimeError(f"9router {stage} failed on {model} ({reason}).") from None
        except APIConnectionError as exc:
            reason = type(exc).__name__
        except StructuredOutputError:
            if index == len(models) - 1 and all("invalid structured output" in failure for failure in failures):
                raise
            reason = "invalid structured output"
        else:
            if index:
                logger.info("9router %s completed using fallback model %s.", stage, model)
            return response
        logger.warning("9router %s via %s failed (%s).", stage, model, reason)
        failures.append(f"{model}: {reason}")
    raise TextRoutesExhausted(f"Text generation for {stage} failed ({'; '.join(failures)}). Check Cloudflare "
                              "Workers AI or the models configured in 9router.")
