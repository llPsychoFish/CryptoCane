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
# PASSWORD/TOKEN/SECRET/API_KEY, then `=`, then a quoted or bare token of at
# least four secret-ish characters. The token class deliberately excludes `$`,
# `{`, `<`, quotes, spaces, `*` and `|`, so `${...}` / `$VAR` / `<...>`
# references, empty values and `sed` replacement programs such as
# `s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=${PW}|` never match.
ASSIGNMENT_RE = (
    r"(^|[^A-Za-z0-9_])[A-Za-z0-9_]*(PASSWORD|TOKEN|SECRET|API_KEY)"
    r"[ \t]*=[ \t]*[\"']?[A-Za-z0-9._~+/-]{4,}([\"' \t]|$)"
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
