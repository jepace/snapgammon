"""Load config.json and build the active vision provider."""

import json
from pathlib import Path

from vision.providers.base import BoardAnalyzerProvider

CONFIG_PATH = Path(__file__).parent.parent / "config.json"

_DEFAULTS = {
    "provider": "gemini",
    "anthropic": {"api_key": "", "model": "claude-opus-4-7"},
    "gemini": {"api_key": "", "model": "gemini-2.5-flash"},
    "analysis": {
        "enabled": False,
        "plies": 3,
        "gnubg_path": "gnubg",
    },
}


def load() -> dict:
    """Return merged config (file values override built-in defaults)."""
    cfg = {k: v.copy() if isinstance(v, dict) else v for k, v in _DEFAULTS.items()}
    if CONFIG_PATH.exists():
        file_cfg = json.loads(CONFIG_PATH.read_text())
        for key, val in file_cfg.items():
            if key.startswith("_"):
                continue
            if isinstance(val, dict) and key in cfg:
                cfg[key].update(val)
            else:
                cfg[key] = val
    return cfg


def make_provider(
    provider_name: str,
    api_key: str,
    model: str,
) -> BoardAnalyzerProvider:
    """Instantiate the named provider with the given credentials."""
    name = provider_name.lower()
    if name == "anthropic":
        from vision.providers.anthropic_provider import AnthropicProvider
        return AnthropicProvider(api_key=api_key, model=model)
    if name == "gemini":
        from vision.providers.gemini_provider import GeminiProvider
        return GeminiProvider(api_key=api_key, model=model)
    raise ValueError(f"Unknown provider: {provider_name!r}. Supported: anthropic, gemini")


PROVIDER_MODELS = {
    "gemini": [
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3-flash",
        "gemini-2.0-flash",
    ],
    "anthropic": ["claude-opus-4-7", "claude-sonnet-4-6", "claude-haiku-4-5-20251001"],
}
