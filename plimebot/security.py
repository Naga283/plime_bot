import re

from plimebot import config

_SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-[0-9A-Za-z\-_]{20,}"),
    re.compile(r"ghp_[0-9A-Za-z]{20,}"),
    re.compile(r"github_pat_[0-9A-Za-z_]{20,}"),
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"),
]


def redact_secrets(text: str) -> str:
    """Mask known API keys, tokens, and configured credentials in output text."""
    if not text:
        return text
    masked = text
    for literal in (config.TELEGRAM_TOKEN, config.GEMINI_API_KEY, config.NGROK_AUTHTOKEN):
        if literal and literal in masked:
            masked = masked.replace(literal, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        masked = pattern.sub("[REDACTED]", masked)
    return masked
