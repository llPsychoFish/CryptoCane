"""Secret-hygiene gate (OPS-04, T-01-08).

Three assertions:

1. ``.env`` is gitignored (``git check-ignore`` exits 0).
2. No tracked file *content* — excluding Markdown / ``.planning/`` docs and the
   ``.env.example`` template — contains a real credential value.
3. ``.env.example`` is tracked and holds only placeholders (empty values,
   ``${...}`` / ``$VAR`` references, or ``<...>`` templates).

The scan matches credential *values*, not the bare token ``PASSWORD``, so
``${APP_PASSWORD}`` templates, ``$VAR`` references and ``<...>`` placeholders do
not false-positive. ``grep`` evaluates line by line, so an empty ``KEY=`` line is
never joined to the next line.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# A credential assignment whose value is a real literal: a key ending in
# PASSWORD/TOKEN/SECRET/API_KEY/CHAT_ID/PING_URL, then `=`, then a quoted or
# bare token of at least four secret-ish characters. The token class deliberately
# excludes `$`, `{`, `<`, quotes, spaces, `*` and `|`, so `${...}` / `$VAR` /
# `<...>` references, empty values and `sed` replacement programs such as
# `s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=${PW}|` never match.
# Character class extended to include `:` `/` `-` for URLs and Telegram bot tokens.
ASSIGNMENT_RE = (
    r"(^|[^A-Za-z0-9_])[A-Za-z0-9_]*(PASSWORD|TOKEN|SECRET|API_KEY|CHAT_ID|PING_URL)"
    r"[ \t]*=[ \t]*[\"']?[A-Za-z0-9._~+/-:-]{4,}([\"' \t]|$)"
)
# A DSN whose password segment looks like a literal secret: starts alphanumeric
# and is at least four characters. `${...}` / `$VAR` / `<...>` / `{...}` do not match.
DSN_RE = (
    r"(postgresql([+]asyncpg)?|dsn)://[^: \t]+:"
    r"[A-Za-z0-9][A-Za-z0-9._~+/=-]{3,}@"
)

# Never scan Markdown/planning docs (they quote placeholder patterns by design)
# or the .env.example template (checked separately for *real* values below).
SCAN_PATHSPECS = (":!*.md", ":!.planning/**", ":!.env.example")


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True
    )


def test_env_is_gitignored():
    result = _git("check-ignore", "-q", ".env")
    assert result.returncode == 0, ".env is not gitignored"


@pytest.mark.parametrize(
    "line",
    [
        "POSTGRES_PASSWORD" + "=supersecret123",
        'API_KEY' + '="abc123def456"',
        "APP_TOKEN" + "='deadbeefcafe'",
        "MY_SECRET" + " = 0f9a8b7c6d",
        "TELEGRAM_CHAT_ID" + "=123456789",
        "HEALTHCHECKS_PING_URL" + "=https://hc-ping.com/abcdef123456",
        "TELEGRAM_BOT_TOKEN" + "=123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
    ],
)
def test_assignment_regex_flags_real_literals(line):
    assert re.search(ASSIGNMENT_RE, line), line


@pytest.mark.parametrize(
    "line",
    [
        "POSTGRES_PASSWORD=",
        "POSTGRES_PASSWORD=${POSTGRES_PW}",
        "API_KEY=$GITHUB_TOKEN",
        "OWNER_PASSWORD=<owner-pw>",
        '  -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=${POSTGRES_PW}|" \\',
        '  -e "s|^APP_PASSWORD=.*|APP_PASSWORD=${APP_PW}|" "$TMP_FILE"',
        "TELEGRAM_CHAT_ID=",
        "TELEGRAM_CHAT_ID=${CHAT_ID}",
        "TELEGRAM_CHAT_ID=<owner-chat-id>",
        "HEALTHCHECKS_PING_URL=",
        "HEALTHCHECKS_PING_URL=${PING_URL}",
        "HEALTHCHECKS_PING_URL=<https://hc-ping.com/check-uuid>",
        "TELEGRAM_BOT_TOKEN=",
        "TELEGRAM_BOT_TOKEN=${BOT_TOKEN}",
        "TELEGRAM_BOT_TOKEN=<from-@botfather>",
    ],
)
def test_assignment_regex_ignores_placeholders_and_sed_programs(line):
    assert not re.search(ASSIGNMENT_RE, line), line


def test_no_credential_values_in_tracked_files():
    for pattern in (ASSIGNMENT_RE, DSN_RE):
        result = _git("grep", "-nIE", "-e", pattern, "--", *SCAN_PATHSPECS)
        # git grep: 0 == match (bad), 1 == clean, >1 == error.
        assert result.returncode in (0, 1), result.stderr
        assert result.returncode == 1 and result.stdout == "", (
            "credential value found in tracked files:\n" + result.stdout
        )


def test_env_example_tracked_and_placeholder_only():
    tracked = _git("ls-files", "--error-unmatch", ".env.example")
    assert tracked.returncode == 0, ".env.example is not tracked"

    content = (REPO_ROOT / ".env.example").read_text()
    for pattern in (ASSIGNMENT_RE, DSN_RE):
        # grep on stdin still evaluates line by line; exit 1 means no match.
        result = subprocess.run(
            ["grep", "-nIE", "-e", pattern],
            input=content,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 1, (
            ".env.example contains a real credential value:\n" + result.stdout
        )


def test_env_example_placeholders_for_phase3_secrets():
    """Verify .env.example has angle-bracket placeholders for the three Phase 3 secrets."""
    content = (REPO_ROOT / ".env.example").read_text()
    # These exact placeholder lines must be present (from 03-02 plan)
    assert "TELEGRAM_BOT_TOKEN=<from-@botfather>" in content
    assert "TELEGRAM_CHAT_ID=<owner-chat-id>" in content
    assert "HEALTHCHECKS_PING_URL=<https://hc-ping.com/<check-uuid>>" in content
    # And no real values for these keys
    for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "HEALTHCHECKS_PING_URL"):
        for line in content.splitlines():
            if line.strip().startswith(f"{key}="):
                value = line.split("=", 1)[1].strip()
                assert value.startswith("<") and value.endswith(">"), (
                    f".env.example {key} has non-placeholder value: {value}"
                )
