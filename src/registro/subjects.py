from __future__ import annotations

import re
import unicodedata

from .models import Subject
from .text import compact_text


def merge_subject_lists(subject_lists: list[list[Subject]]) -> list[Subject]:
    by_name: dict[str, Subject] = {}
    for subjects in subject_lists:
        for subject in subjects:
            normalized_name = normalize_subject(subject.name)
            existing = by_name.get(normalized_name)
            if existing and existing.subject_id != subject.subject_id:
                raise RuntimeError(
                    "conflicting Axios subject ids for "
                    f"'{existing.name}': {existing.subject_id} and {subject.subject_id}"
                )
            if not existing:
                by_name[normalized_name] = subject
    return list(by_name.values())


def resolve_subject(subjects: list[Subject], query: str) -> Subject | None:
    if not subjects:
        return None

    name = resolve_subject_name([subject.name for subject in subjects], query)
    if name is None:
        return None
    normalized_name = normalize_subject(name)
    for subject in subjects:
        if normalize_subject(subject.name) == normalized_name:
            return subject
    return None


def resolve_subject_name(names: list[str], query: str) -> str | None:
    unique_names = list(dict.fromkeys(name for name in names if name))
    if not unique_names:
        return None

    normalized_query = normalize_subject(query)
    exact = [name for name in unique_names if normalize_subject(name) == normalized_query]
    if len(exact) == 1:
        return exact[0]

    partial = [name for name in unique_names if normalized_query in normalize_subject(name)]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        choices = ", ".join(partial)
        raise RuntimeError(f"subject '{query}' is ambiguous: {choices}")
    return None


def subject_matches(value: str, query: str) -> bool:
    return normalize_subject(value) == normalize_subject(query)


def normalize_subject(value: str) -> str:
    text = unicodedata.normalize("NFKD", compact_text(value).casefold())
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = re.sub(r"[^\w]+", " ", text, flags=re.ASCII)
    return " ".join(text.split())
