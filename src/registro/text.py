from __future__ import annotations

import html
from typing import Any


def clean_text(value: Any) -> str:
    text = html.unescape(str(value or ""))
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def compact_text(value: Any) -> str:
    return " ".join(clean_text(value).split())


def clean_url(value: str) -> str:
    return value.strip().removeprefix("<").removesuffix(">")
