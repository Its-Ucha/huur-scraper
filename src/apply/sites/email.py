from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from typing import Mapping

from src.apply.base import (
    AdapterOutcome,
    ApplyAdapter,
    ApplyContext,
    ApplyFailedError,
    NeedsUserError,
)
from src.apply.models import GMAIL_HOST, GMAIL_PORT, SMTP_SITE, Applicant, SiteAccount
from src.models.listing import Listing

DEFAULT_SUBJECT = "Reactie op {address}"
MASK = "•••"
AUTH_MESSAGE = "Gmail refused the login. Check the app password with /accounts."
REFUSED_MESSAGE = "The mail server refused the recipient address."
CONNECT_MESSAGE = "Couldn't reach the mail server."

_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def listing_placeholders(listing: Listing) -> dict[str, str]:
    features = listing.raw_features or {}
    street = (features.get("street") or "").strip()
    number = (features.get("house_number") or "").strip()
    address = f"{street} {number}".strip() if street else listing.title
    return {
        "address": address,
        "price": f"€{listing.rent_price}" if listing.rent_price is not None else "",
        "link": listing.source_url,
        "title": listing.title,
        "city": listing.city or "",
    }


def _fill(template: str, values: Mapping[str, str]) -> str:
    # Unknown keys render as "" and stray braces are left alone, so user text can't break sending.
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), ""), template)


def _details(listing: Listing, applicant: Applicant, values: Mapping[str, str]) -> list[str]:
    lines: list[tuple[str, str]] = []
    home = ", ".join(part for part in (values["address"], values["price"]) if part)
    lines.append(("Woning", home))
    lines.append(("Advertentie", values["link"]))
    lines.append(("Naam", applicant.full_name or ""))
    lines.append(("Telefoon", applicant.phone or ""))
    lines.append(("E-mail", applicant.email or ""))
    lines.append(("Geboortedatum", applicant.date_of_birth or ""))
    if applicant.household_size:
        size = applicant.household_size
        lines.append(("Huishouden", f"{size} personen" if size != 1 else "1 persoon"))
    work = ", ".join(p for p in (applicant.employment_type, applicant.employer) if p)
    lines.append(("Werk", work))
    out = [f"{label}: {value}" for label, value in lines if value]
    if applicant.gross_monthly_income:
        out.append(f"Bruto maandinkomen (huishouden): € {applicant.gross_monthly_income}")
    return out


def render_application_email(
    listing: Listing, applicant: Applicant, sender: str, options: Mapping[str, str]
) -> EmailMessage:
    values = listing_placeholders(listing)
    msg = EmailMessage()
    msg["From"] = formataddr((applicant.full_name or "", sender))
    msg["To"] = options["to"]
    msg["Reply-To"] = applicant.email or sender
    msg["Subject"] = _fill(options.get("subject", DEFAULT_SUBJECT), values)
    parts = [
        _fill(applicant.motivation or "", values).strip("\r\n"),
        "\n".join(_details(listing, applicant, values)),
        (applicant.signature or "").strip(),
    ]
    msg.set_content("\n\n".join(p for p in parts if p) + "\n")
    return msg


def mask_preview(text: str, applicant: Applicant) -> str:
    secrets = [
        applicant.email,
        applicant.phone,
        applicant.date_of_birth,
        applicant.gross_monthly_income,
    ]
    for secret in sorted((str(s) for s in secrets if s not in (None, "")), key=len, reverse=True):
        text = text.replace(secret, MASK)
    return text


def _open_session(account: SiteAccount, timeout: int) -> smtplib.SMTP:
    """Connect, STARTTLS and log in. Nothing is sent; failures carry fixed text only."""
    smtp = None
    try:
        smtp = smtplib.SMTP(account.host or GMAIL_HOST, account.port or GMAIL_PORT, timeout=timeout)
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(account.username, account.password)
        return smtp
    except smtplib.SMTPAuthenticationError:
        _quit(smtp)
        raise NeedsUserError(AUTH_MESSAGE) from None
    except (smtplib.SMTPException, OSError):
        _quit(smtp)
        raise ApplyFailedError(CONNECT_MESSAGE) from None


def _quit(smtp: smtplib.SMTP | None) -> None:
    if smtp is None:
        return
    try:
        smtp.quit()
    except Exception:
        pass


def check_smtp_login(account: SiteAccount, timeout: int) -> None:
    _quit(_open_session(account, timeout))


class EmailAdapter(ApplyAdapter):
    name = "email"
    account_site = SMTP_SITE
    required_fields = frozenset({"full_name", "email", "phone", "motivation"})

    def apply(self, ctx: ApplyContext) -> AdapterOutcome:
        account = ctx.account
        recipient = ctx.options.get("to")
        if account is None:
            raise NeedsUserError("Link your smtp account with /accounts")
        if not recipient:
            raise ApplyFailedError("No recipient address is configured for this site.")
        sender = account.username
        try:
            msg = render_application_email(ctx.listing, ctx.applicant, sender, ctx.options)
        except ValueError:
            raise ApplyFailedError("The email couldn't be built from your details.") from None
        if ctx.dry_run:
            return AdapterOutcome("Dry run", preview=mask_preview(msg.get_content(), ctx.applicant))
        smtp = _open_session(account, self.settings.request_timeout_seconds)
        try:
            ctx.checkpoint_submitting()
            refused = smtp.send_message(msg, to_addrs=[recipient, sender])
        finally:
            _quit(smtp)
        if refused and recipient in refused:
            # Only the sender's copy went out. After the checkpoint, so it lands as submission_unknown.
            raise RuntimeError(REFUSED_MESSAGE)
        return AdapterOutcome(f"Email sent to {recipient}")
