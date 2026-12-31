from __future__ import annotations

from src.apply.base import ApplyAdapter

APPLY_FACTORIES: dict[str, type[ApplyAdapter]] = {}
