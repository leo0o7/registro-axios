from __future__ import annotations

import argparse
import os
import sys

import requests

from .client import RegistroClient
from .config import credentials_from_args, load_dotenv, prompt
from .constants import DEFAULT_PAGE_SIZE
from .curl import parse_curl_file
from .models import Subject
from .output import write_rows
from .subjects import resolve_subject, resolve_subject_name, subject_matches


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch Axios Registro Elettronico lesson topics and homework."
    )
    add_auth_args(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)

    add_fetch_parser(
        subparsers,
        "argomenti",
        "fetch lesson topics",
        "fetch all available lesson topics",
    )
    add_fetch_parser(
        subparsers,
        "compiti",
        "fetch homework and tests",
        "fetch all available homework and tests",
    )
    subparsers.add_parser("subjects", help="print known subjects and exit")
    return parser.parse_args(argv)


def add_auth_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--auth",
        choices=("auto", "browser", "manual", "requests"),
        default="auto",
        help="manual uses a captured browser Cookie/rvt/referer; auto tries direct login then browser",
    )
    parser.add_argument("--headed", action="store_true", help="show the browser during login")
    parser.add_argument("--debug", action="store_true", help="print sanitized request diagnostics")
    parser.add_argument(
        "--curl-file",
        help="read Cookie/rvt/referer from a saved curl command; use '-' for stdin",
    )
    parser.add_argument("--cookie", default=os.environ.get("REGISTRO_COOKIE"), help="raw Cookie header for --auth manual")
    parser.add_argument("--rvt", default=os.environ.get("REGISTRO_RVT"), help="rvt header for --auth manual")
    parser.add_argument("--referer", default=os.environ.get("REGISTRO_REFERER"), help="referer header for --auth manual")
    parser.add_argument("--customer-id", default=os.environ.get("REGISTRO_CUSTOMER_ID"))
    parser.add_argument("--username", default=os.environ.get("REGISTRO_USERNAME"))
    parser.add_argument("--password", default=os.environ.get("REGISTRO_PASSWORD"))
    parser.add_argument(
        "--customer-id-spid",
        default=os.environ.get("REGISTRO_CUSTOMER_ID_SPID"),
        help="defaults to --customer-id",
    )


def add_fetch_parser(
    subparsers: argparse._SubParsersAction,
    name: str,
    help_text: str,
    all_help: str,
) -> None:
    parser = subparsers.add_parser(name, help=help_text)
    parser.add_argument("subject", nargs="?", help="subject name as shown by Axios")
    parser.add_argument("--subject-id", help="Axios fsMateria/iMatId value")
    parser.add_argument("--all", action="store_true", help=all_help)
    parser.add_argument("--format", choices=("text", "json", "csv"), default="text")
    parser.add_argument("--page-size", type=positive_int, default=DEFAULT_PAGE_SIZE)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    client: RegistroClient | None = None
    if args.curl_file and args.auth == "auto":
        args.auth = "manual"

    if args.command in ("argomenti", "compiti"):
        validation_error = validate_fetch_args(args)
        if validation_error:
            print(validation_error, file=sys.stderr)
            return 2

    try:
        if args.auth == "manual":
            client = manual_client_from_args(args)
            return run_command(args, client)

        customer_id, username, password, customer_id_spid = credentials_from_args(args)
        first_auth = "requests" if args.auth == "auto" else args.auth
        try:
            client = login_client(args, customer_id, username, password, customer_id_spid, first_auth)
        except RuntimeError as exc:
            if args.auth != "auto" or not should_retry_with_browser(exc):
                raise
            if args.debug:
                print("debug: requests login failed; retrying with browser auth", file=sys.stderr)
            client = login_client(args, customer_id, username, password, customer_id_spid, "browser")
        return run_command(args, client)
    except (RuntimeError, requests.RequestException) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        if client:
            client.close()

    return 0


def validate_fetch_args(args: argparse.Namespace) -> str | None:
    if args.all and (args.subject or args.subject_id):
        return "Use either --all or one subject, not both."
    if args.subject and args.subject_id:
        return "Use either a subject name or --subject-id, not both."
    if not args.all and not args.subject and not args.subject_id:
        return f"Pass a subject, --subject-id, or --all for {args.command}."
    return None


def login_client(
    args: argparse.Namespace,
    customer_id: str,
    username: str,
    password: str,
    customer_id_spid: str | None,
    auth: str,
) -> RegistroClient:
    if auth == "requests":
        return RegistroClient.login_with_requests(
            customer_id=customer_id,
            username=username,
            password=password,
            customer_id_spid=customer_id_spid,
            debug=args.debug,
        )

    return RegistroClient.login_with_browser(
        customer_id=customer_id,
        username=username,
        password=password,
        customer_id_spid=customer_id_spid,
        headed=args.headed,
        debug=args.debug,
    )


def manual_client_from_args(args: argparse.Namespace) -> RegistroClient:
    curl_values = parse_curl_file(args.curl_file) if args.curl_file else {}
    cookie_header = args.cookie or curl_values.get("cookie") or prompt("Cookie header: ")
    rvt = args.rvt or curl_values.get("rvt") or prompt("rvt header: ")
    referer = args.referer or curl_values.get("referer") or prompt("Referer header: ")
    return RegistroClient.from_manual_session(
        cookie_header=cookie_header,
        rvt=rvt,
        referer=referer,
        debug=args.debug,
    )


def run_command(args: argparse.Namespace, client: RegistroClient) -> int:
    subjects = client.load_subjects()
    if args.command == "subjects":
        return print_subjects(client, subjects)

    return run_fetch_command(args, client, subjects)


def run_fetch_command(
    args: argparse.Namespace,
    client: RegistroClient,
    subjects: list[Subject],
) -> int:
    resource_name = args.command
    fetch_rows = client.fetch_compiti if resource_name == "compiti" else client.fetch_argomenti

    subject_id = args.subject_id
    client_side_subject_filter = args.subject if args.subject and not args.all else None
    if args.subject and not subject_id:
        match = resolve_subject(subjects, args.subject)
        if match:
            subject_id = match.subject_id
            client_side_subject_filter = None
        else:
            known = ", ".join(subject.name for subject in subjects)
            if known:
                raise RuntimeError(
                    f"could not resolve subject '{args.subject}' to an Axios subject id. "
                    f"Known subjects: {known}"
                )

    rows = fetch_rows(subject_id, args.page_size)
    if client_side_subject_filter:
        materia = resolve_subject_name([row["materia"] for row in rows], client_side_subject_filter)
        if materia:
            rows = [row for row in rows if subject_matches(row["materia"], materia)]
        else:
            rows = []
        if not rows:
            raise RuntimeError(
                f"could not find {resource_name} for subject '{client_side_subject_filter}'. "
                "Run subjects to inspect names returned by Axios, or pass --subject-id."
            )

    write_rows(rows, args.format, resource_name)
    return 0


def should_retry_with_browser(exc: RuntimeError) -> bool:
    message = str(exc)
    return "HTTP 400" in message or "Bad Request" in message


def positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return number


def print_subjects(client: RegistroClient, subjects: list[Subject]) -> int:
    if subjects:
        for subject in subjects:
            print(f"{subject.name}\t{subject.subject_id}")
        return 0

    rows = client.fetch_argomenti(None, DEFAULT_PAGE_SIZE)
    for name in sorted({row["materia"] for row in rows if row["materia"]}):
        print(name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
