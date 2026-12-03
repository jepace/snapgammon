"""Load config.json and build the active vision provider."""

import json
from pathlib import Path

from vision.providers.base import BoardAnalyzerProvider

CONFIG_PATH = Path(__file__).parent.parent / "config.json"

_DEFAULTS = {
    "provider": "gemini",
    "anthropic": {"api_key": "", "model": "claude-opus-4-8"},
    # Pro (not Flash) by default — accuracy matters far more than speed here.
    "gemini": {"api_key": "", "model": "gemini-2.5-pro"},
    "analysis": {
        "enabled": False,
        "engine": "gnubg",
        "plies": 4,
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


# Analysis engines, keyed by the `analysis.engine` config value. Imports are
# deferred so a missing optional engine only breaks that engine, not startup.
ANALYSIS_ENGINES = ("gnubg",)


def make_engine(analysis_cfg: dict):
    """Instantiate the configured analysis engine."""
    name = str(analysis_cfg.get("engine", "gnubg")).lower()
    if name == "gnubg":
        from analysis.gnubg_engine import GnubgEngine
        return GnubgEngine(
            gnubg_path=analysis_cfg.get("gnubg_path", "gnubg"),
            default_plies=int(analysis_cfg.get("plies", 4)),
        )
    raise ValueError(
        f"Unknown analysis engine: {name!r}. Supported: {', '.join(ANALYSIS_ENGINES)}"
    )


# Models are listed best-for-this-task first. For board reading, prefer the
# strongest (Pro / Opus) over the fast (Flash / Haiku) variants — counting and
# spatial accuracy matter more than latency.
PROVIDER_MODELS = {
    "gemini": [
        "gemini-2.5-pro",
        "gemini-2.5-flash",
        "gemini-2.0-flash",
    ],
    "anthropic": ["claude-opus-4-8", "claude-sonnet-4-6", "claude-haiku-4-5-20251001"],
}
