from __future__ import annotations

import re
import sys
from pathlib import Path

from .text import clean_url


def parse_curl_file(path: str) -> dict[str, str]:
    if path == "-":
        text = sys.stdin.read()
    else:
        text = Path(path).read_text(encoding="utf-8")

    values: dict[str, str] = {}
    cookie = extract_curl_cookie(text)
    if cookie:
        values["cookie"] = cookie
    for header in ("rvt", "referer"):
        value = extract_curl_header(text, header)
        if value:
            values[header] = clean_url(value) if header == "referer" else value
    return values


def extract_curl_cookie(text: str) -> str | None:
    for pattern in (
        r"(?:^|\s)(?:-b|--cookie)\s+(['\"])(.*?)\1",
        r"(?:^|\s)-H\s+(['\"])cookie\s*:\s*(.*?)\1",
    ):
        match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
        if match:
            return match.group(2).strip()
    return None


def extract_curl_header(text: str, name: str) -> str | None:
    pattern = rf"(?:^|\s)-H\s+(['\"]){re.escape(name)}\s*:\s*(.*?)\1"
    match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
    return match.group(2).strip() if match else None


def cookie_names(cookie_header: str) -> list[str]:
    names = []
    for item in cookie_header.split(";"):
        name = item.strip().split("=", 1)[0]
        if name:
            names.append(name)
    return names
