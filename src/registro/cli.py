from __future__ import annotations

import argparse
import csv
import getpass
import html
import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


BASE_URL = "https://registrofamiglie.axioscloud.it"
LOGIN_URL = f"{BASE_URL}/Pages/SD/SD_Login.aspx"
APP_AJAX_URL = f"{BASE_URL}/Pages/APP/APP_Ajax_Get.aspx"
ACTION_ARGOMENTI_PAGE = "FAMILY_REGISTRO_CLASSE_ARGOMENTI"
ACTION_ARGOMENTI_LISTA = "FAMILY_REGISTRO_CLASSE_ARGOMENTI_LISTA"
ACTION_COMPITI_PAGE = "FAMILY_REGISTRO_CLASSE_COMPITI"
ACTION_COMPITI_LISTA = "FAMILY_REGISTRO_CLASSE_COMPITI_LISTA"
ACTION_DASHBOARD_LOAD = "DashboardLoad"
DEFAULT_PAGE_SIZE = 10
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
)
@dataclass(frozen=True)
class Subject:
    name: str
    subject_id: str


@dataclass
class RegistroClient:
    session: requests.Session
    rvt: str
    referer: str
    dashboard_html: str
    user_agent: str = USER_AGENT
    debug: bool = False
    playwright: Any | None = None
    browser: Any | None = None
    context: Any | None = None
    page: Any | None = None
    cookie_header: str | None = None
    manual_session: bool = False

    @classmethod
    def login_with_requests(
        cls,
        *,
        customer_id: str,
        username: str,
        password: str,
        customer_id_spid: str | None = None,
        user_agent: str = USER_AGENT,
        debug: bool = False,
    ) -> "RegistroClient":
        session = requests.Session()
        session.headers.update({"User-Agent": user_agent})

        session.get(LOGIN_URL, timeout=30)

        response = session.post(
            LOGIN_URL,
            data={
                "customerid": customer_id,
                "username": username,
                "password": password,
                "customeridSpid": customer_id_spid or customer_id,
            },
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": BASE_URL,
                "Referer": LOGIN_URL,
            },
            allow_redirects=False,
            timeout=30,
        )

        if response.is_redirect:
            dashboard_url = urljoin(LOGIN_URL, response.headers["Location"])
            dashboard = session.get(
                dashboard_url,
                headers={"Referer": LOGIN_URL},
                allow_redirects=True,
                timeout=30,
            )
        else:
            dashboard_url = response.url
            dashboard = response

        dashboard.raise_for_status()
        dashboard_url = dashboard.url or dashboard_url
        rvt = extract_rvt(dashboard.text)
        if not rvt:
            message = extract_login_message(dashboard.text)
            suffix = f": {message}" if message else ""
            raise RuntimeError(f"login did not reach the dashboard or did not expose _AXToken{suffix}")

        client = cls(
            session=session,
            rvt=rvt,
            referer=dashboard_url,
            dashboard_html=dashboard.text,
            user_agent=user_agent,
            debug=debug,
        )
        client.debug_log(
            f"requests login ok: referer={client.referer}, rvt_len={len(client.rvt)}, "
            f"cookies={sorted(session.cookies.keys())}"
        )
        try:
            client.app_request(ACTION_DASHBOARD_LOAD, None, method="GET")
            client.debug_log("DashboardLoad call succeeded")
        except (RuntimeError, requests.RequestException) as exc:
            client.debug_log(f"DashboardLoad call failed (non-fatal): {exc}")
        return client

    @classmethod
    def login_with_browser(
        cls,
        *,
        customer_id: str,
        username: str,
        password: str,
        customer_id_spid: str | None = None,
        user_agent: str = USER_AGENT,
        headed: bool = False,
        debug: bool = False,
    ) -> "RegistroClient":
        playwright = None
        browser = None
        try:
            playwright = sync_playwright().start()
            browser = playwright.chromium.launch(headless=not headed)
            context = browser.new_context(user_agent=user_agent)
            page = context.new_page()
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
            page.locator("form.login-form input#customerid").fill(customer_id)
            page.locator("form.login-form #login_normale input[name='username']").fill(username)
            page.locator("form.login-form #login_normale input[name='password']").fill(password)

            page.locator("form.login-form #login_normale button[type='submit']").click()
            try:
                page.wait_for_url(lambda url: "SD_Login.aspx" not in url, timeout=30_000)
            except PlaywrightTimeoutError:
                pass

            try:
                rvt = page.evaluate("document.getElementById('_AXToken')?.value") or None
            except PlaywrightError:
                rvt = None

            dashboard_html = page.content()
            referer = page.url
            cookies = context.cookies(BASE_URL)
        except PlaywrightError as exc:
            if browser:
                browser.close()
            if playwright:
                playwright.stop()
            raise RuntimeError(
                "browser login failed: "
                f"{compact_text(str(exc))}. If the browser executable is missing, run: "
                "uv run playwright install chromium"
            ) from exc

        if not rvt:
            if browser:
                browser.close()
            if playwright:
                playwright.stop()
            message = extract_login_message(dashboard_html)
            suffix = f": {message}" if message else ""
            raise RuntimeError(f"browser login did not expose _AXToken{suffix}")

        session = requests.Session()
        session.headers.update({"User-Agent": user_agent})
        for cookie in cookies:
            session.cookies.set(
                cookie["name"],
                cookie["value"],
                domain=cookie.get("domain"),
                path=cookie.get("path") or "/",
            )

        client = cls(
            session=session,
            rvt=rvt,
            referer=referer,
            dashboard_html=dashboard_html,
            user_agent=user_agent,
            debug=debug,
            playwright=playwright,
            browser=browser,
            context=context,
            page=page,
        )
        client.debug_log(
            f"browser login ok: referer={client.referer}, rvt_len={len(client.rvt)}, "
            f"cookies={sorted(session.cookies.keys())}"
        )
        return client

    @classmethod
    def from_manual_session(
        cls,
        *,
        cookie_header: str,
        rvt: str,
        referer: str,
        user_agent: str = USER_AGENT,
        debug: bool = False,
    ) -> "RegistroClient":
        session = requests.Session()
        session.headers.update({"User-Agent": user_agent})
        client = cls(
            session=session,
            rvt=rvt.strip(),
            referer=clean_url(referer),
            dashboard_html="",
            user_agent=user_agent,
            debug=debug,
            cookie_header=cookie_header.strip(),
            manual_session=True,
        )
        client.debug_log(
            f"manual session loaded: referer={client.referer}, rvt_len={len(client.rvt)}, "
            f"cookie_names={cookie_names(cookie_header)}"
        )
        return client

    def close(self) -> None:
        if self.browser:
            self.browser.close()
            self.browser = None
        if self.playwright:
            self.playwright.stop()
            self.playwright = None

    def app_request(
        self,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        method: str = "POST",
    ) -> requests.Response:
        body = "" if payload is None else json.dumps(payload, separators=(",", ":"))
        if self.page:
            response = self.browser_app_request(action, body, method=method)
            self.validate_app_response(action, response, method, body)
            return response

        headers = {
            "accept": "application/json, text/javascript, */*; q=0.01",
            "accept-language": "en-GB,en-US;q=0.9,en;q=0.8",
            "origin": BASE_URL,
            "priority": "u=1, i",
            "referer": self.referer,
            "rvt": self.rvt,
            "sec-ch-ua": '"Chromium";v="147", "Not.A/Brand";v="8"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"macOS"',
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
            "user-agent": self.user_agent,
            "x-requested-with": "XMLHttpRequest",
        }
        if self.cookie_header:
            headers["cookie"] = self.cookie_header
        url = f"{APP_AJAX_URL}?Action={action}"
        if method == "GET":
            response = self.session.get(url, headers=headers, timeout=30)
        else:
            headers["content-type"] = "application/x-www-form-urlencoded; charset=UTF-8"
            response = self.session.post(url, headers=headers, data=body, timeout=30)

        self.validate_app_response(action, response, method, body)
        return response

    def browser_app_request(self, action: str, body: str, *, method: str) -> requests.Response:
        result = self.page.evaluate(
            """
            async ({ url, method, rvt, body }) => {
                const headers = {
                    "accept": "application/json, text/javascript, */*; q=0.01",
                    "rvt": rvt,
                    "x-requested-with": "XMLHttpRequest",
                };
                const options = { method, headers, credentials: "same-origin" };
                if (method !== "GET") {
                    headers["content-type"] = "application/x-www-form-urlencoded; charset=UTF-8";
                    options.body = body;
                }

                const response = await fetch(url, options);
                const responseHeaders = {};
                response.headers.forEach((value, key) => responseHeaders[key] = value);
                return {
                    status: response.status,
                    statusText: response.statusText,
                    url: response.url,
                    headers: responseHeaders,
                    body: await response.text(),
                };
            }
            """,
            {
                "url": f"{APP_AJAX_URL}?Action={action}",
                "method": method,
                "rvt": self.rvt,
                "body": body,
            },
        )

        response = requests.Response()
        response.status_code = int(result["status"])
        response.reason = str(result.get("statusText") or "")
        response.url = str(result.get("url") or "")
        response._content = str(result.get("body") or "").encode("utf-8")
        response.encoding = "utf-8"
        response.headers.update(result.get("headers") or {})
        return response

    def validate_app_response(
        self,
        action: str,
        response: requests.Response,
        method: str,
        body: str,
    ) -> None:
        self.debug_log(
            f"{method} {action}: status={response.status_code}, "
            f"payload={body or '<empty>'}, response={compact_text(response.text[:200])}"
        )
        if not response.ok:
            preview = compact_text(response.text[:300])
            detail = f": {preview}" if preview else ""
            raise RuntimeError(f"Axios request failed for {action}: HTTP {response.status_code}{detail}")

    def debug_log(self, message: str) -> None:
        if self.debug:
            print(f"debug: {message}", file=sys.stderr)

    def load_subjects(self) -> list[Subject]:
        page_subjects: list[list[Subject]] = [parse_subjects(self.dashboard_html)]
        for action in (ACTION_ARGOMENTI_PAGE, ACTION_COMPITI_PAGE):
            for method, payload in (("GET", None), ("POST", {}), ("POST", None)):
                try:
                    response = self.app_request(action, payload, method=method)
                except (RuntimeError, requests.RequestException):
                    continue
                subjects = parse_subjects(extract_html_payload(response))
                if subjects:
                    page_subjects.append(subjects)
                    break

        return merge_subject_lists(page_subjects)

    def _fetch_paginated_action(
        self,
        action: str,
        subject_id: str | None,
        page_size: int,
        normalize_row: Callable[[Any], dict[str, str]],
        resource_name: str,
    ) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        start = 0
        draw = 2
        total: int | None = None

        while total is None or start < total:
            payload = {
                "draw": draw,
                "columns": {},
                "order": [],
                "start": start,
                "length": page_size,
                "search": {"value": "", "regex": False},
                "iMatId": subject_id or "",
            }
            response = self.app_request(action, payload)
            data = response_json(response)
            batch = data.get("data") or []
            if not isinstance(batch, list):
                raise RuntimeError(f"unexpected {resource_name} response: 'data' is not a list")

            rows.extend(normalize_row(row) for row in batch)
            total = parse_int(data.get("recordsFiltered"), data.get("recordsTotal"), len(rows))

            if not batch:
                break
            start += len(batch)
            draw += 1

        return rows

    def fetch_argomenti(self, subject_id: str | None, page_size: int) -> list[dict[str, str]]:
        return self._fetch_paginated_action(
            ACTION_ARGOMENTI_LISTA,
            subject_id,
            page_size,
            normalize_argomento,
            "argomenti",
        )

    def fetch_compiti(self, subject_id: str | None, page_size: int) -> list[dict[str, str]]:
        return self._fetch_paginated_action(
            ACTION_COMPITI_LISTA,
            subject_id,
            page_size,
            normalize_compito,
            "compiti",
        )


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
        if args.all and (args.subject or args.subject_id):
            print("Use either --all or one subject, not both.", file=sys.stderr)
            return 2
        if args.subject and args.subject_id:
            print("Use either a subject name or --subject-id, not both.", file=sys.stderr)
            return 2
        if not args.all and not args.subject and not args.subject_id:
            print(f"Pass a subject, --subject-id, or --all for {args.command}.", file=sys.stderr)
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


def credentials_from_args(args: argparse.Namespace) -> tuple[str, str, str, str | None]:
    customer_id = args.customer_id or prompt("Codice fiscale scuola: ")
    username = args.username or prompt("Utente: ")
    password = args.password or getpass.getpass("Password: ")
    customer_id_spid = args.customer_id_spid or None
    return customer_id, username, password, customer_id_spid


def prompt(label: str) -> str:
    if not sys.stdin.isatty():
        raise RuntimeError(f"missing required credential: {label.rstrip(': ')}")
    value = input(label).strip()
    if not value:
        raise RuntimeError(f"missing required credential: {label.rstrip(': ')}")
    return value


def clean_url(value: str) -> str:
    return value.strip().removeprefix("<").removesuffix(">")


def cookie_names(cookie_header: str) -> list[str]:
    names = []
    for item in cookie_header.split(";"):
        name = item.strip().split("=", 1)[0]
        if name:
            names.append(name)
    return names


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


def clean_text(value: Any) -> str:
    text = html.unescape(str(value or ""))
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def compact_text(value: Any) -> str:
    return " ".join(clean_text(value).split())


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


if __name__ == "__main__":
    raise SystemExit(main())
