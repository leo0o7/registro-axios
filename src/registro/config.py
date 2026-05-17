from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path


def load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def credentials_from_args(args: object) -> tuple[str, str, str, str | None]:
    customer_id = getattr(args, "customer_id") or prompt("Codice fiscale scuola: ")
    username = getattr(args, "username") or prompt("Utente: ")
    password = getattr(args, "password") or getpass.getpass("Password: ")
    customer_id_spid = getattr(args, "customer_id_spid") or None
    return customer_id, username, password, customer_id_spid


def prompt(label: str) -> str:
    if not sys.stdin.isatty():
        raise RuntimeError(f"missing required credential: {label.rstrip(': ')}")
    value = input(label).strip()
    if not value:
        raise RuntimeError(f"missing required credential: {label.rstrip(': ')}")
    return value
