from __future__ import annotations

from src.apply.base import ApplyAdapter
from src.apply.sites.email import EmailAdapter

APPLY_FACTORIES: dict[str, type[ApplyAdapter]] = {"email": EmailAdapter}
