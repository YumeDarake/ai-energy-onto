"""Project-wide configuration loader."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

_CONFIG_PATH = Path(__file__).parent.parent / "config.yaml"
_cache: dict[str, Any] | None = None


def load() -> dict[str, Any]:
    """Load and cache config.yaml from the project root.

    Returns:
        Parsed configuration dictionary.
    """
    global _cache
    if _cache is None:
        with open(_CONFIG_PATH, encoding="utf-8") as fh:
            _cache = yaml.safe_load(fh)
    return _cache


def tickers() -> list[str]:
    """Return the list of target ticker symbols."""
    return load()["tickers"]


def path(key: str) -> Path:
    """Return a resolved Path for a named output directory.

    Args:
        key: One of the keys under ``paths:`` in config.yaml.

    Returns:
        Absolute Path, created if it does not exist.
    """
    root = Path(__file__).parent.parent
    target = root / load()["paths"][key]
    target.mkdir(parents=True, exist_ok=True)
    return target
