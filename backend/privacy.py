"""Privacy, PII redaction, and safe public memory helpers for MEMORA AI."""

from __future__ import annotations

import re

PUBLIC_TICKET_MEMORY_PROBLEM_NOTICE = (
    "Shared troubleshooting steps verified from a resolved support case."
)

_SENSITIVE_RULES: list[tuple[str, re.Pattern[str], object]] = [
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        "connection_string",
        re.compile(
            r"\b(?:postgres(?:ql)?(?:\+\w+)?|mysql|redis|mongodb(?:\+srv)?|https?)://[^\s:@/]+:[^\s@/]+@",
            re.IGNORECASE,
        ),
        lambda m: f"{m.group(0).split('://', 1)[0]}://[REDACTED_CREDENTIALS]@",
    ),
    (
        "token",
        re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}\b", re.IGNORECASE),
        "Bearer [REDACTED_TOKEN]",
    ),
    (
        "token",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        "[REDACTED_TOKEN]",
    ),
    (
        "api_key",
        re.compile(
            r"\b(?:sk-[A-Za-z0-9_-]{16,}|pk-(?:live|test)-[A-Za-z0-9_-]{16,}"
            r"|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}"
            r"|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|meko_[A-Za-z0-9_-]{12,})\b"
        ),
        "[REDACTED_API_KEY]",
    ),
    (
        "credential",
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|api_?key|access_?token|auth_?token|private_?key|client_?secret)\b"
            r'(\s*[:=]\s*)(?:"[^"\r\n]+"|\'[^\'\r\n]+\'|[^\s,;]+)'
        ),
        lambda m: f"{m.group(1)}{m.group(2)}[REDACTED_SECRET]",
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (
        "ssn",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "[REDACTED_SSN]",
    ),
    (
        "phone",
        re.compile(
            r"(?i)(\b(?:phone|mobile|cell|tel)\b\s*(?:number|no\.?)?\s*[:#=-]?\s*)\+?\d[\d\s().-]{6,}\d\b"
        ),
        lambda m: f"{m.group(1)}[REDACTED_PHONE]",
    ),
    (
        "phone",
        re.compile(
            r"(?<!\w)(?:\+\d{1,3}[\s.-](?:\(\d{2,4}\)[\s.-]?|\d{2,4}[\s.-])"
            r"|(?:\(\d{3}\)[\s.-]?|\d{3}[-.\s]))\d{3}[-.\s]\d{4}\b"
        ),
        "[REDACTED_PHONE]",
    ),
    (
        "personal_id",
        re.compile(
            r"(?i)(\b(?:student|employee|staff|roll|user)\s*(?:id|no\.?|number)\b\s*[:#=-]\s*)[A-Za-z0-9_-]{3,}"
        ),
        lambda m: f"{m.group(1)}[REDACTED_ID]",
    ),
]


def find_sensitive_categories(text: str | None) -> list[str]:
    """Return sorted distinct categories of sensitive data detected in text."""
    if not text:
        return []
    found: set[str] = set()
    for category, pattern, _replacement in _SENSITIVE_RULES:
        if pattern.search(text):
            found.add(category)
    return sorted(found)


def has_sensitive_data(text: str | None) -> bool:
    return bool(find_sensitive_categories(text))


def redact_sensitive_text(text: str | None) -> str | None:
    """Replace emails, phone numbers, personal IDs, tokens, and credentials."""
    if text is None or not text:
        return text
    redacted = text
    for _category, pattern, replacement in _SENSITIVE_RULES:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def public_memory_title(
    category: str | None,
    memory_id: int | str | None,
    *,
    raw_title: str | None = None,
    from_ticket: bool = False,
) -> str:
    """Return a privacy-safe shared memory title for customer-facing responses."""
    if from_ticket:
        label = (category or "IT Support").strip()
        if memory_id is not None and str(memory_id).strip():
            return f"Verified {label} Solution #{memory_id}"
        return f"Verified {label} Solution"
    sanitized = redact_sensitive_text(raw_title) if raw_title else ""
    return sanitized or "Verified Knowledge Base Solution"
