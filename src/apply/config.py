from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class ApplyConfig:
    source: str
    adapter: str
    enabled: bool
    options: dict[str, str]


def load_apply_configs(path: Path) -> dict[str, ApplyConfig]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    configs: dict[str, ApplyConfig] = {}
    for source in data.get("sources", []):
        block = source.get("apply")
        if not block:
            continue
        options = {
            str(key): str(value)
            for key, value in block.items()
            if key not in ("adapter", "enabled")
        }
        configs[source["name"]] = ApplyConfig(
            source=source["name"],
            adapter=str(block["adapter"]),
            enabled=bool(block.get("enabled", True)),
            options=options,
        )
    return configs
