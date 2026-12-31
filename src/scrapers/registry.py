from __future__ import annotations

from pathlib import Path

import yaml

from src.policy.risk_policy import SourceMode, SourcePolicy
from src.scrapers.quiet import QUIET_MIN_INTERVAL


def load_source_policies(file_path: Path) -> list[SourcePolicy]:
    data = yaml.safe_load(file_path.read_text(encoding="utf-8"))
    sources = data.get("sources", [])
    policies: list[SourcePolicy] = []

    for source in sources:
        policies.append(
            SourcePolicy(
                name=source["name"],
                mode=SourceMode(source["mode"]),
                min_interval_seconds=int(source["min_interval_seconds"]),
                max_retries=int(source["max_retries"]),
                auto_disable_on_block=bool(source["auto_disable_on_block"]),
                conditional=bool(source.get("conditional", False)),
            )
        )

    return policies


def slowest_scrape_interval_seconds(policies: list[SourcePolicy]) -> int:
    intervals = [p.min_interval_seconds for p in policies if p.mode == SourceMode.SCRAPE]
    if not intervals:
        return 0
    # Sources slow down to QUIET_MIN_INTERVAL at night, so listings can be that old.
    return max(max(intervals), QUIET_MIN_INTERVAL)
