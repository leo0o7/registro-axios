# registro-axios

`registro-axios` is a small command-line tool for exporting lesson topics (`argomenti`) and homework/tests (`compiti`) from Axios Registro Elettronico.

It logs in to the Axios family portal, discovers the subjects available in the current account, fetches all matching pages, and prints the result as text, JSON, or CSV.

This is an unofficial project. It is not affiliated with Axios Italia, Axios Registro Elettronico, or any school.

## Setup

```bash
uv sync
```

The normal login flow uses your Axios school code, username, and password. You can pass them through environment variables, or omit them and let the command prompt for missing values:

```bash
export REGISTRO_CUSTOMER_ID="YOUR_SCHOOL_CODE"
export REGISTRO_USERNAME="YOUR_USERNAME"
export REGISTRO_PASSWORD="YOUR_PASSWORD"
```

You can also copy `.env.example` to `.env` for local use.

The tool first tries a direct HTTP login. If Axios rejects that session with `400 Bad Request`, it automatically retries with a real browser session. Install the browser dependency if you want that fallback:

```bash
uv run playwright install chromium
```

## Usage

List subjects available in the current session:

```bash
uv run registro-axios subjects
```

Fetch lesson topics for a subject by name:

```bash
uv run registro-axios argomenti "SUBJECT_NAME"
```

Fetch homework/tests for a subject by name:

```bash
uv run registro-axios compiti "SUBJECT_NAME"
```

The command tries to match the subject name against the subjects returned by Axios. If Axios does not expose subject IDs, it fetches all available rows and filters them by the `materia` field returned by the API.

Fetch all available lesson topics:

```bash
uv run registro-axios argomenti --all
```

Fetch all available homework/tests:

```bash
uv run registro-axios compiti --all
```

If subject-name matching is not enough, pass the Axios subject ID directly:

```bash
uv run registro-axios argomenti --subject-id "AXIOS_SUBJECT_ID"
```

## Output Formats

Text output is the default:

```bash
uv run registro-axios argomenti "SUBJECT_NAME"
```

Use JSON output:

```bash
uv run registro-axios argomenti "SUBJECT_NAME" --format json
```

Use CSV output:

```bash
uv run registro-axios compiti "SUBJECT_NAME" --format csv
```

For request diagnostics without printing credentials or cookies:

```bash
uv run registro-axios --debug argomenti "SUBJECT_NAME"
```

## Manual Session

If automated authentication fails, you can reuse headers from a working browser request. Copy a browser `curl` command for an Axios Registro request and pipe it into the CLI:

```bash
pbpaste | uv run registro-axios --curl-file - compiti "SUBJECT_NAME"
```

Or pass the values explicitly:

```bash
REGISTRO_COOKIE="COOKIE_HEADER_FROM_BROWSER" \
REGISTRO_RVT="RVT_HEADER_FROM_BROWSER" \
REGISTRO_REFERER="AXIOS_DASHBOARD_REFERER" \
uv run registro-axios --auth manual argomenti "SUBJECT_NAME"
```

Manual sessions can also list subjects when Axios exposes the subject dropdown:

```bash
uv run registro-axios --auth manual subjects
```

## Security

Treat credentials, cookies, `rvt` values, referers, copied `curl` commands, and exported data as private. They may grant account access or contain school data. Do not publish them in issues, logs, screenshots, or committed files.
