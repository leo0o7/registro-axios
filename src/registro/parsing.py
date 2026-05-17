from __future__ import annotations

import html
import re
from typing import Any

import requests
from bs4 import BeautifulSoup

from .models import Subject
from .text import compact_text


def extract_rvt(page_html: str) -> str | None:
    soup = BeautifulSoup(page_html, "html.parser")
    token = soup.find("input", {"id": "_AXToken"}) or soup.find("input", {"name": "_AXToken"})
    if token and token.get("value"):
        return str(token["value"])

    match = re.search(r"_AXToken[^>]+value=['\"]([^'\"]+)", page_html)
    return html.unescape(match.group(1)) if match else None


def extract_login_message(page_html: str) -> str | None:
    soup = BeautifulSoup(page_html, "html.parser")
    message = soup.select_one("#ServerMessage")
    if not message:
        return None
    text = compact_text(message.get_text(" "))
    return text or None


def extract_html_payload(response: requests.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text

    if isinstance(data, dict):
        for key in ("html", "Html", "HTML", "data", "Data"):
            value = data.get(key)
            if isinstance(value, str):
                return value
    return response.text


def parse_subjects(page_html: str) -> list[Subject]:
    soup = BeautifulSoup(page_html, "html.parser")
    select = soup.find("select", {"id": "fsMateria"})
    if not select:
        return []

    subjects: list[Subject] = []
    for option in select.find_all("option"):
        subject_id = str(option.get("value") or "").strip()
        name = compact_text(option.get_text(" "))
        if subject_id and name:
            subjects.append(Subject(name=name, subject_id=subject_id))
    return subjects


def response_json(response: requests.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError as exc:
        preview = compact_text(response.text[:300])
        raise RuntimeError(f"expected JSON from Axios, got: {preview}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("unexpected Axios response: root JSON value is not an object")
    return data


def parse_int(*values: Any) -> int:
    for value in values:
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return 0
