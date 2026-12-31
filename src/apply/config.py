from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import yaml

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ApplyConfig:
    source: str
    adapter: str
    enabled: bool
    options: dict[str, str]


def _parse_enabled(source: str, value: object) -> bool:
    """The kill switch: a real bool, or the strings "true"/"false". Anything else is off."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    LOGGER.warning("Apply block of source %s has an unclear enabled value; treating it as disabled", source)
    return False


def load_apply_configs(path: Path) -> dict[str, ApplyConfig]:
    """Reads the optional `apply:` blocks. A malformed block is skipped with a warning that
    names only the source, never the block's contents."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    sources = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(sources, list):
        return {}
    configs: dict[str, ApplyConfig] = {}
    for source in sources:
        if not isinstance(source, dict) or "apply" not in source:
            continue
        name = source.get("name")
        if not isinstance(name, str) or not name:
            LOGGER.warning("Skipping an apply block on a source without a name")
            continue
        block = source.get("apply")
        if not block:
            continue
        if not isinstance(block, dict) or not isinstance(block.get("adapter"), str) or not block["adapter"]:
            LOGGER.warning("Skipping malformed apply block of source %s (needs a mapping with an adapter)", name)
            continue
        options = {
            str(key): str(value)
            for key, value in block.items()
            if key not in ("adapter", "enabled")
        }
        configs[name] = ApplyConfig(
            source=name,
            adapter=block["adapter"],
            enabled=_parse_enabled(name, block["enabled"]) if "enabled" in block else True,
            options=options,
        )
    return configs
