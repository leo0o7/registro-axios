from __future__ import annotations

from typing import Any

from .text import clean_text, compact_text


def normalize_argomento(row: Any) -> dict[str, str]:
    if not isinstance(row, dict):
        raise RuntimeError("unexpected argomenti response: row is not an object")
    return {
        "giorno": clean_text(row.get("giorno")),
        "materia": compact_text(row.get("materia")),
        "testo": clean_text(row.get("testo")),
        "inserito": compact_text(row.get("inserito")),
    }


def normalize_compito(row: Any) -> dict[str, str]:
    if not isinstance(row, dict):
        raise RuntimeError("unexpected compiti response: row is not an object")
    return {
        "giorno": clean_text(row.get("giorno")),
        "materia": compact_text(row.get("materia")),
        "testo": clean_text(row.get("testo")),
        "verifica": clean_text(row.get("verifica")),
        "inserito": compact_text(row.get("inserito")),
    }
