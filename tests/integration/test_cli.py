"""CLI exit-contract tests (success criterion 2).

The pure exit-code decision is unit-tested; the end-to-end rejection runs the
real ``python -m app.cli try-write-unclosed`` subprocess against the test DB
(DSNs overridden so the CLI can never touch the dev database).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.cli import (
    EXIT_OK,
    EXIT_OTHER_ERROR,
    EXIT_REJECTED,
    EXIT_UNEXPECTED_SUCCESS,
    decide_exit_code,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_decide_exit_code_contract():
    # 23514 rejection -> 3 normally, 0 with --expect-reject.
    assert decide_exit_code(rejected=True, succeeded=False, expect_reject=False) == 3
    assert decide_exit_code(rejected=True, succeeded=False, expect_reject=False) == EXIT_REJECTED
    assert decide_exit_code(rejected=True, succeeded=False, expect_reject=True) == EXIT_OK
    # Unexpected insert success is never inverted.
    assert decide_exit_code(rejected=False, succeeded=True, expect_reject=False) == (
        EXIT_UNEXPECTED_SUCCESS
    )
    assert decide_exit_code(rejected=False, succeeded=True, expect_reject=True) == (
        EXIT_UNEXPECTED_SUCCESS
    )
    # Any other error -> 2.
    assert (
        decide_exit_code(rejected=False, succeeded=False, expect_reject=False)
        == EXIT_OTHER_ERROR
    )


def _cli_env(test_dsns: dict[str, str]) -> dict[str, str]:
    """Point the CLI at the test DB so it can never write the dev database."""
    env = dict(os.environ)
    env["DATABASE_URL"] = test_dsns["owner"]
    env["INGEST_DATABASE_URL"] = test_dsns["ingest"]
    env["APP_DATABASE_URL"] = test_dsns["app"]
    return env


def _run_cli(args: list[str], test_dsns: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=REPO_ROOT,
        env=_cli_env(test_dsns),
        capture_output=True,
        text=True,
    )


@pytest.mark.db
async def test_cli_unclosed_exits_nonzero(test_dsns, _migrated_test_db):
    result = _run_cli(["try-write-unclosed"], test_dsns)
    assert result.returncode == 3, result.stdout + result.stderr
    assert "rejected as required" in result.stdout


@pytest.mark.db
async def test_cli_expect_reject_exits_zero(test_dsns, _migrated_test_db):
    result = _run_cli(["try-write-unclosed", "--expect-reject"], test_dsns)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "rejected as required" in result.stdout
