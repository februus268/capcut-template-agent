"""Shared 9router client configuration."""

import os
from pathlib import Path

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI


def build_9router_client(*, timeout: int = 60, max_retries: int = 1) -> ChatOpenAI:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    api_key = os.getenv("OPENAI_API_KEY")
    base_url = os.getenv("OPENAI_BASE_URL")
    if not (api_key and api_key.strip()) or not (base_url and base_url.strip()):
        raise ValueError("Set OPENAI_API_KEY and OPENAI_BASE_URL for 9router in .env.")

    try:
        return ChatOpenAI(
            api_key=api_key,
            base_url=base_url,
            model=os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini"),
            use_responses_api=False,
            timeout=timeout,
            max_retries=max_retries,
        )
    except Exception as exc:
        raise RuntimeError(f"Could not configure 9router ({type(exc).__name__}).") from None
