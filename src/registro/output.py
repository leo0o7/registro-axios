from __future__ import annotations

import csv
import json
import sys


def write_rows(rows: list[dict[str, str]], output_format: str, resource_name: str) -> None:
    if output_format == "json":
        json.dump(rows, sys.stdout, ensure_ascii=False, indent=2)
        print()
        return

    if output_format == "csv":
        fieldnames = ("giorno", "materia", "testo", "inserito")
        if resource_name == "compiti":
            fieldnames = ("giorno", "materia", "testo", "verifica", "inserito")
        writer = csv.DictWriter(sys.stdout, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        return

    if resource_name == "compiti":
        write_compiti_text(rows)
        return

    write_argomenti_text(rows)


def write_argomenti_text(rows: list[dict[str, str]]) -> None:
    for row in rows:
        author = f" ({row['inserito']})" if row["inserito"] else ""
        print(f"{row['giorno']} - {row['materia']}{author}")
        print(row["testo"])
        print()


def write_compiti_text(rows: list[dict[str, str]]) -> None:
    for row in rows:
        author = f" ({row['inserito']})" if row["inserito"] else ""
        print(f"{row['giorno']} - {row['materia']}{author}")
        if row["testo"]:
            print(f"Compito: {row['testo']}")
        if row["verifica"]:
            print(f"Verifica: {row['verifica']}")
        print()
