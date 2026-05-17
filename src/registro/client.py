from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urljoin

import requests
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .constants import (
    ACTION_ARGOMENTI_LISTA,
    ACTION_ARGOMENTI_PAGE,
    ACTION_COMPITI_LISTA,
    ACTION_COMPITI_PAGE,
    ACTION_DASHBOARD_LOAD,
    APP_AJAX_URL,
    BASE_URL,
    LOGIN_URL,
    USER_AGENT,
)
from .curl import cookie_names
from .models import Subject
from .parsing import extract_html_payload, extract_login_message, extract_rvt, parse_int, parse_subjects, response_json
from .rows import normalize_argomento, normalize_compito
from .subjects import merge_subject_lists
from .text import clean_url, compact_text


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
