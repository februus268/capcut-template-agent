"""Shared 9router client configuration."""

import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langchain_core.exceptions import OutputParserException
from openai import APIConnectionError, APIStatusError
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)
DOTENV_PATH = Path(__file__).resolve().parents[2] / ".env"
T = TypeVar("T")
Model = TypeVar("Model", bound=BaseModel)


class StructuredOutputError(ValueError):
    """The provider replied but the result cannot be used by the next node."""


def build_9router_client(*, model: str | None = None, timeout: int = 60, max_retries: int = 1) -> ChatOpenAI:
    load_dotenv(DOTENV_PATH)
    api_key = os.getenv("OPENAI_API_KEY")
    base_url = os.getenv("OPENAI_BASE_URL")
    if not (api_key and api_key.strip()) or not (base_url and base_url.strip()):
        raise ValueError("Set OPENAI_API_KEY and OPENAI_BASE_URL for 9router in .env.")

    try:
        return ChatOpenAI(
            api_key=api_key,
            base_url=base_url,
            model=model or os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini"),
            use_responses_api=False,
            timeout=timeout,
            max_retries=max_retries,
        )
    except Exception as exc:
        raise RuntimeError(f"Could not configure 9router ({type(exc).__name__}).") from None


def invoke_structured(client: ChatOpenAI, schema: type[Model], messages: list[tuple[str, str]]) -> Model:
    try:
        response = client.with_structured_output(schema, method="function_calling").invoke(messages)
    except (ValidationError, OutputParserException):
        raise StructuredOutputError(f"9router returned invalid structured output for {schema.__name__}.") from None
    if not isinstance(response, schema):
        raise StructuredOutputError(f"9router returned no structured {schema.__name__}.")
    return response


def run_9router_request(
    stage: str, request: Callable[[ChatOpenAI, bool], T], *, timeout: int = 60, fallback_timeout: int | None = None,
) -> T:
    """Try the configured chat routes in order, with a bounded attempt per route."""
    load_dotenv(DOTENV_PATH)
    primary = os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini").strip() or "gpt-4o-mini"
    alternates = [model.strip() for model in os.getenv("OPENAI_FALLBACK_MODELS", "").split(",") if model.strip()]
    models = list(dict.fromkeys((primary, *alternates)))
    failures: list[str] = []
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
                raise RuntimeError(f"9router {stage} rejected the connection ({reason}). Check OPENAI_API_KEY.") from None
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
    raise RuntimeError(f"9router {stage} failed ({'; '.join(failures)}). Check the routed providers or OPENAI_FALLBACK_MODELS.")
