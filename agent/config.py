"""Model provider settings, read from environment variables."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

REQUIRED = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODELS")


@dataclass(frozen=True)
class Config:
    base_url: str
    api_key: str = field(repr=False)  # keep the key out of logs
    models: tuple[str, ...]


def load_config(env: Mapping[str, str] = os.environ) -> Config:
    """Return the settings, or raise ValueError naming what is missing."""
    values = {name: env.get(name, "").strip() for name in REQUIRED}
    models = tuple(m.strip() for m in values["LLM_MODELS"].split(",") if m.strip())
    missing = [name for name in REQUIRED if not values[name]]
    if not models and "LLM_MODELS" not in missing:
        missing.append("LLM_MODELS")
    if missing:
        raise ValueError("Missing settings: " + ", ".join(missing))
    return Config(values["LLM_BASE_URL"], values["LLM_API_KEY"], models)
