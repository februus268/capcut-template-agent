"""Load creative guidance stored with the pipeline."""

from pathlib import Path


def load_skill(name: str) -> str:
    return Path(__file__).with_name(name).read_text(encoding="utf-8").strip()
