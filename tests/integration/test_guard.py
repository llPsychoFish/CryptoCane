"""Guard integration tests against the real Postgres roles (D-07, D-08, T-01-02).

Every test runs against the separate ``cryptocane_test`` database and the real
``cryptocane_ingest`` / ``cryptocane_app`` roles — never a mock, never SQLite.
Permission assertions check SQLSTATE 42501 explicitly; rejection assertions check
SQLSTATE 23514 and confirm nothing was stored.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import asyncpg
import pytest

from app.domain.time import timeframe_to_timedelta

pytestmark = pytest.mark.db

UPSERT = "SELECT public.upsert_closed($1, $2, $3, $4, $5, $6, $7, $8, $9)"
# Explicit casts let NULL arguments be typed (asyncpg cannot infer NULL params).
UPSERT_CAST = (
    "SELECT public.upsert_closed("
    "$1::text, $2::text, $3::text, $4::timestamptz, "
    "$5::numeric, $6::numeric, $7::numeric, $8::numeric, $9::numeric)"
)
UPSERT_SIG = (
    "public.upsert_closed(text,text,text,timestamptz,"
    "numeric,numeric,numeric,numeric,numeric)"
)


def _closed_open_time(hours_ago: int = 2) -> datetime:
    """Start of the hour ``hours_ago`` ago — its close is safely in the past."""
    now = datetime.now(UTC)
    return now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=hours_ago)


def _ohlc(close: Decimal = Decimal("100200")) -> tuple[Decimal, ...]:
    # Sane OHLC: high >= max(open, close), low <= min(open, close), open > 0.
    return (
        Decimal("100000"),
        Decimal("100500"),
        Decimal("99500"),
        close,
        Decimal("12.345"),
    )


def _severity(message) -> str | None:
    return getattr(message, "severity", None) or (getattr(message, "meta", None) or {}).get(
        "severity"
    )


async def test_direct_insert_denied(ingest_conn: asyncpg.Connection):
    open_time = _closed_open_time()
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError) as excinfo:
        await ingest_conn.execute(
            "INSERT INTO public.candles "
            "(exchange, instrument, timeframe, open_time, open, high, low, close, volume) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
            "binance", "BTC/USDT", "1h", open_time, *_ohlc(),
        )
    assert excinfo.value.sqlstate == "42501"


async def test_direct_update_delete_truncate_denied(ingest_conn: asyncpg.Connection):
    statements = (
        "UPDATE public.candles SET close = close WHERE false",
        "DELETE FROM public.candles WHERE false",
        "TRUNCATE public.candles",
    )
    for statement in statements:
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError) as excinfo:
            await ingest_conn.execute(statement)
        assert excinfo.value.sqlstate == "42501", statement


async def test_unclosed_bar_rejected(
    ingest_conn: asyncpg.Connection, owner_conn: asyncpg.Connection
):
    # The current hour is still open: its close (+1h) is strictly after now().
    open_time = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    with pytest.raises(asyncpg.exceptions.CheckViolationError) as excinfo:
        await ingest_conn.fetchval(
            UPSERT, "binance", "BTC/USDT", "1h", open_time, *_ohlc()
        )
    assert excinfo.value.sqlstate == "23514"
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 0


async def test_unknown_timeframe_rejected(
    ingest_conn: asyncpg.Connection, owner_conn: asyncpg.Connection
):
    open_time = _closed_open_time()
    with pytest.raises(asyncpg.exceptions.CheckViolationError) as excinfo:
        await ingest_conn.fetchval(
            UPSERT, "binance", "BTC/USDT", "7m", open_time, *_ohlc()
        )
    assert excinfo.value.sqlstate == "23514"
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 0


async def test_null_input_rejected(
    ingest_conn: asyncpg.Connection, owner_conn: asyncpg.Connection
):
    open_time = _closed_open_time()
    open_, high, low, close, volume = _ohlc()

    # NULL open_time: the explicit NULL gate must fire before interval math.
    with pytest.raises(asyncpg.exceptions.CheckViolationError) as exc_open:
        await ingest_conn.fetchval(
            UPSERT_CAST, "binance", "BTC/USDT", "1h", None, open_, high, low, close, volume
        )
    assert exc_open.value.sqlstate == "23514"

    # NULL close: rejected by the same gate, not a downstream NOT NULL error.
    with pytest.raises(asyncpg.exceptions.CheckViolationError) as exc_close:
        await ingest_conn.fetchval(
            UPSERT_CAST, "binance", "BTC/USDT", "1h", open_time, open_, high, low, None, volume
        )
    assert exc_close.value.sqlstate == "23514"

    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 0


async def test_unaligned_open_time_rejected(
    ingest_conn: asyncpg.Connection, owner_conn: asyncpg.Connection
):
    # WR-04: an already-closed bar whose open_time is off the timeframe grid must
    # be rejected even though open_time + tf is in the past. The PK is the exact
    # open_time, so an unaligned feed would otherwise duplicate a logical bar.
    past = datetime.now(UTC) - timedelta(days=1)
    cases = {
        "1h": past.replace(minute=30, second=0, microsecond=0),
        "4h": past.replace(hour=3, minute=0, second=0, microsecond=0),
    }
    for timeframe, open_time in cases.items():
        with pytest.raises(asyncpg.exceptions.CheckViolationError) as excinfo:
            await ingest_conn.fetchval(
                UPSERT, "binance", "BTC/USDT", timeframe, open_time, *_ohlc()
            )
        assert excinfo.value.sqlstate == "23514", timeframe
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 0


async def test_timeframe_mappings_agree(owner_conn: asyncpg.Connection):
    # SQL function and Python agree on the three supported timeframes.
    for timeframe in ("1h", "4h", "1d"):
        sql_interval = await owner_conn.fetchval(
            "SELECT public.timeframe_interval($1)", timeframe
        )
        assert sql_interval == timeframe_to_timedelta(timeframe)

    # The CHECK constraint accepts exactly those three via a direct owner INSERT.
    open_time = datetime(2020, 1, 1, tzinfo=UTC)
    for timeframe in ("1h", "4h", "1d"):
        await owner_conn.execute(
            "INSERT INTO public.candles "
            "(exchange, instrument, timeframe, open_time, open, high, low, close, volume) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
            "binance", "BTC/USDT", timeframe, open_time, *_ohlc(),
        )
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 3

    # Anything else is rejected by the CHECK constraint with 23514.
    with pytest.raises(asyncpg.exceptions.CheckViolationError) as excinfo:
        await owner_conn.execute(
            "INSERT INTO public.candles "
            "(exchange, instrument, timeframe, open_time, open, high, low, close, volume) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
            "binance", "BTC/USDT", "7m", open_time, *_ohlc(),
        )
    assert excinfo.value.sqlstate == "23514"


async def test_1d_close_time_absolute_under_dst_session_timezone(
    owner_conn: asyncpg.Connection,
):
    # WR-03: '1d' must be a fixed 24 h, matching Python's timedelta(days=1), even
    # when the session timezone observes DST. 2024-03-10 06:00 UTC is 01:00 EST,
    # and America/New_York springs forward at 02:00 that day; a calendar-day
    # interval would land at 05:00 UTC the next day (23 h later), whereas an
    # absolute 24 h interval lands at 06:00 UTC — equal to the Python contract.
    await owner_conn.execute("SET TIME ZONE 'America/New_York'")
    try:
        open_time = datetime(2024, 3, 10, 6, 0, tzinfo=UTC)
        sql_close = await owner_conn.fetchval(
            "SELECT $1::timestamptz + public.timeframe_interval('1d')", open_time
        )
    finally:
        await owner_conn.execute("SET TIME ZONE 'UTC'")

    assert sql_close == open_time + timeframe_to_timedelta("1d")


async def test_candle_check_rejects_bad_signs(owner_conn: asyncpg.Connection):
    # WR-05: the tightened CHECK rejects negative volume and non-positive low
    # (both passed the original constraint, which only required open > 0).
    insert = (
        "INSERT INTO public.candles "
        "(exchange, instrument, timeframe, open_time, open, high, low, close, volume) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)"
    )
    open_time = datetime(2020, 1, 1, tzinfo=UTC)
    base = ("binance", "BTC/USDT", "1h", open_time)
    open_, high, low, close_, vol = _ohlc()

    with pytest.raises(asyncpg.exceptions.CheckViolationError) as neg_volume:
        await owner_conn.execute(insert, *base, open_, high, low, close_, Decimal("-1"))
    assert neg_volume.value.sqlstate == "23514"

    with pytest.raises(asyncpg.exceptions.CheckViolationError) as zero_low:
        await owner_conn.execute(insert, *base, open_, high, Decimal("0"), close_, vol)
    assert zero_low.value.sqlstate == "23514"

    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 0


async def test_default_privileges_future_table(
    owner_conn: asyncpg.Connection,
    ingest_conn: asyncpg.Connection,
    app_conn: asyncpg.Connection,
):
    await owner_conn.execute("CREATE TABLE public._priv_probe (id int)")
    try:
        # Default privileges grant SELECT on future owner tables to both roles.
        assert await ingest_conn.fetchval("SELECT count(*) FROM public._priv_probe") == 0
        assert await app_conn.fetchval("SELECT count(*) FROM public._priv_probe") == 0

        for conn in (ingest_conn, app_conn):
            for statement in (
                "INSERT INTO public._priv_probe VALUES (1)",
                "UPDATE public._priv_probe SET id = 2 WHERE false",
                "DELETE FROM public._priv_probe WHERE false",
                "TRUNCATE public._priv_probe",
            ):
                with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError) as excinfo:
                    await conn.execute(statement)
                assert excinfo.value.sqlstate == "42501", statement
    finally:
        await owner_conn.execute("DROP TABLE IF EXISTS public._priv_probe")


async def test_upsert_idempotent(
    ingest_conn: asyncpg.Connection, owner_conn: asyncpg.Connection
):
    open_time = _closed_open_time()
    args = ("binance", "BTC/USDT", "1h", open_time, *_ohlc())

    assert await ingest_conn.fetchval(UPSERT, *args) is True
    count_after_first = await owner_conn.fetchval("SELECT count(*) FROM public.candles")
    assert count_after_first == 1

    assert await ingest_conn.fetchval(UPSERT, *args) is False
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == count_after_first


async def test_upsert_mismatch_warns(
    ingest_conn: asyncpg.Connection, owner_conn: asyncpg.Connection
):
    open_time = _closed_open_time()
    stored_args = ("binance", "BTC/USDT", "1h", open_time, *_ohlc(Decimal("100200")))
    assert await ingest_conn.fetchval(UPSERT, *stored_args) is True

    key_sql = (
        "SELECT open, high, low, close, volume FROM public.candles "
        "WHERE exchange = $1 AND instrument = $2 AND timeframe = $3 AND open_time = $4"
    )
    before = tuple(await owner_conn.fetchrow(key_sql, *stored_args[:4]))

    captured: list = []

    def listener(_connection, message) -> None:  # asyncpg passes (conn, message)
        captured.append(message)

    ingest_conn.add_log_listener(listener)
    try:
        # Same key, different but still-sane close -> drift warning, no overwrite.
        changed_args = ("binance", "BTC/USDT", "1h", open_time, *_ohlc(Decimal("100100")))
        returned = await ingest_conn.fetchval(UPSERT, *changed_args)
    finally:
        ingest_conn.remove_log_listener(listener)

    assert returned is False
    after = tuple(await owner_conn.fetchrow(key_sql, *stored_args[:4]))
    assert after == before
    assert await owner_conn.fetchval("SELECT count(*) FROM public.candles") == 1

    warnings = [m for m in captured if _severity(m) == "WARNING"]
    assert warnings, f"no WARNING captured (got {[getattr(m, 'message', m) for m in captured]})"
    text = " ".join(m.message for m in warnings)
    assert "binance" in text and "BTC/USDT" in text and "1h" in text and "close" in text


async def test_execute_privilege_only_ingest(
    owner_conn: asyncpg.Connection,
    ingest_conn: asyncpg.Connection,
    app_conn: asyncpg.Connection,
):
    # Ingest holds EXECUTE; the app role does not.
    ingest_exec = await ingest_conn.fetchval(
        "SELECT has_function_privilege(current_user, $1, 'EXECUTE')", UPSERT_SIG
    )
    app_exec = await app_conn.fetchval(
        "SELECT has_function_privilege(current_user, $1, 'EXECUTE')", UPSERT_SIG
    )
    assert ingest_exec is True
    assert app_exec is False

    # PUBLIC must not hold EXECUTE either. PUBLIC is not a role, so inspect the
    # function ACL: no row with grantee = 0 (PUBLIC) and privilege_type = EXECUTE.
    public_exec_rows = await owner_conn.fetchval(
        """
        SELECT count(*)
        FROM pg_proc p
        CROSS JOIN LATERAL aclexplode(
            coalesce(p.proacl, acldefault('f', p.proowner))
        ) acl
        WHERE p.oid = $1::regprocedure
          AND acl.grantee = 0
          AND acl.privilege_type = 'EXECUTE'
        """,
        UPSERT_SIG,
    )
    assert public_exec_rows == 0


# --- Phase 3 state tables and SECURITY DEFINER writers (T-03-03) -------------
# Additive: the same SELECT-only / DML-denied matrix applied to the four new
# tables, and the EXECUTE/PUBLIC ACL check applied to the four new writers.

PHASE3_TABLES = {
    "stream_state": "exchange",
    "alert_state": "subject",
    "repair_log": "exchange",
    "headlines": "url_hash",
}

PHASE3_WRITER_SIGS = (
    "public.record_heartbeat(text,text,text,timestamptz,timestamptz,text)",
    "public.record_repair(text,text,text,timestamptz,timestamptz,integer,integer,text)",
    "public.record_alert_event(text,text,text,timestamptz)",
    "public.insert_headline(text,text,text,timestamptz,timestamptz)",
)


@pytest.mark.parametrize("table,first_column", sorted(PHASE3_TABLES.items()))
async def test_phase3_state_table_select_only(
    table: str,
    first_column: str,
    ingest_conn: asyncpg.Connection,
    app_conn: asyncpg.Connection,
):
    # Both runtime roles may read the new tables.
    for conn in (ingest_conn, app_conn):
        assert await conn.fetchval(f"SELECT count(*) FROM public.{table}") == 0

    # No direct DML path: every write verb is rejected with 42501.
    for conn in (ingest_conn, app_conn):
        for statement in (
            f"INSERT INTO public.{table} DEFAULT VALUES",
            f"UPDATE public.{table} SET {first_column} = {first_column} WHERE false",
            f"DELETE FROM public.{table} WHERE false",
            f"TRUNCATE public.{table}",
        ):
            with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError) as excinfo:
                await conn.execute(statement)
            assert excinfo.value.sqlstate == "42501", statement


@pytest.mark.parametrize("signature", PHASE3_WRITER_SIGS)
async def test_phase3_writer_execute_and_no_public(
    signature: str,
    owner_conn: asyncpg.Connection,
    ingest_conn: asyncpg.Connection,
    app_conn: asyncpg.Connection,
):
    # Both runtime roles hold EXECUTE on every Phase 3 writer.
    for conn in (ingest_conn, app_conn):
        assert (
            await conn.fetchval(
                "SELECT has_function_privilege(current_user, $1, 'EXECUTE')",
                signature,
            )
            is True
        ), signature

    # PUBLIC must not hold EXECUTE (REVOKE ALL … FROM PUBLIC ran).
    public_exec_rows = await owner_conn.fetchval(
        """
        SELECT count(*)
        FROM pg_proc p
        CROSS JOIN LATERAL aclexplode(
            coalesce(p.proacl, acldefault('f', p.proowner))
        ) acl
        WHERE p.oid = $1::regprocedure
          AND acl.grantee = 0
          AND acl.privilege_type = 'EXECUTE'
        """,
        signature,
    )
    assert public_exec_rows == 0, signature
