from __future__ import annotations

import datetime as dt
import re

NOT_SET = "—"


def parse_income(text: str) -> int:
    cleaned = re.sub(r"[€\s]", "", text or "")
    if not re.fullmatch(r"[\d.,]+", cleaned) or not re.search(r"\d", cleaned):
        raise ValueError("Income must be a number, for example 4200.")
    if "." in cleaned and "," in cleaned:
        decimal = "." if cleaned.rfind(".") > cleaned.rfind(",") else ","
        thousands = "," if decimal == "." else "."
        whole = cleaned.replace(thousands, "").split(decimal)[0]
    else:
        separator = "." if "." in cleaned else "," if "," in cleaned else None
        if separator is None:
            whole = cleaned
        else:
            parts = cleaned.split(separator)
            if len(parts) > 2 or len(parts[1]) == 3:
                whole = "".join(parts) if all(len(p) == 3 for p in parts[1:]) else parts[0]
            else:
                whole = parts[0]
    if not whole.isdigit():
        raise ValueError("Income must be a number, for example 4200.")
    value = int(whole)
    if not 1 <= value <= 100000:
        raise ValueError("Income must be between 1 and 100000 euros per month.")
    return value


def parse_household(text: str) -> int:
    try:
        value = int((text or "").strip())
    except ValueError:
        raise ValueError("Household size must be a whole number from 1 to 12.") from None
    if not 1 <= value <= 12:
        raise ValueError("Household size must be a whole number from 1 to 12.")
    return value


def parse_birth_date(text: str) -> str:
    cleaned = (text or "").strip()
    parsed = None
    for pattern in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            parsed = dt.datetime.strptime(cleaned, pattern).date()
            break
        except ValueError:
            continue
    if parsed is None:
        raise ValueError("Use a real date as dd-mm-yyyy, for example 03-02-1995.")
    today = dt.date.today()
    age = today.year - parsed.year - ((today.month, today.day) < (parsed.month, parsed.day))
    if not 16 <= age <= 110:
        raise ValueError("Date of birth must give an age between 16 and 110.")
    return parsed.isoformat()


def validate_email(text: str) -> str:
    cleaned = (text or "").strip()
    local, at, domain = cleaned.partition("@")
    if not (local and at and "@" not in domain and "." in domain.strip(".") and not any(c.isspace() for c in cleaned)):
        raise ValueError("Enter a valid email address.")
    return cleaned


def normalize_app_password(text: str) -> str:
    cleaned = re.sub(r"\s+", "", text or "")
    if len(cleaned) != 16:
        raise ValueError("A Gmail app password is 16 characters (spaces are ignored).")
    return cleaned


def mask(value: str | None) -> str:
    if value is None or str(value) == "":
        return NOT_SET
    return f"{str(value)[0]}•••"
