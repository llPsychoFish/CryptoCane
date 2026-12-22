"""Pure alert decision tests (D-11/D-12: cooldown, reminder, recovery, venue-wide collapse).

No DB, no network, fake clock — the state machine is a pure function over
injected `now`, `StreamHealth` list, and `AlertRecord` dict.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.healthstreams import (
    DEFAULT_COOLDOWN,
    DEFAULT_REMINDER,
    OVERDUE_GRACE,
    AlertRecord,
    StreamHealth,
    decide_alerts,
)

# Fixed fake clock base
NOW = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
TF_1H = timedelta(hours=1)


def _make_stream(
    *,
    exchange: str = "binance",
    instrument: str = "BTC/USDT",
    timeframe: str = "1h",
    last_closed_bar: datetime | None,
    next_due: datetime,
) -> StreamHealth:
    return StreamHealth(
        exchange=exchange,
        instrument=instrument,
        timeframe=timeframe,
        last_closed_bar=last_closed_bar,
        next_due=next_due,
    )


def _subject(exchange: str, instrument: str, timeframe: str) -> str:
    return f"{exchange}:{instrument}/{timeframe}"


class TestSingleStreamAlertLifecycle:
    """One stream: stalled -> cooldown -> reminder -> recovered."""

    def test_first_overdue_emits_stalled(self):
        """First time overdue -> exactly one 'stalled' alert."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        stream = _make_stream(
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        alerts = decide_alerts(NOW, [stream], {})
        assert len(alerts) == 1
        assert alerts[0].kind == "stalled"
        assert alerts[0].subject == _subject("binance", "BTC/USDT", "1h")

    def test_repeat_within_cooldown_emits_nothing(self):
        """Re-evaluating within 1h cooldown -> no alerts."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        stream = _make_stream(
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        # First evaluation: emits stalled
        alerts1 = decide_alerts(NOW, [stream], {})
        assert len(alerts1) == 1

        # Simulate the record being persisted (open state)
        record = AlertRecord(
            subject=alerts1[0].subject,
            problem_kind="stream_stalled",
            state="open",
            first_sent_at=NOW,
            last_sent_at=NOW,
            last_reminder_at=None,
        )
        alert_state = {(record.subject, record.problem_kind): record}

        # Re-evaluate at +5 min (inside cooldown) -> nothing
        alerts2 = decide_alerts(NOW + timedelta(minutes=5), [stream], alert_state)
        assert len(alerts2) == 0

        # Re-evaluate at +30 min -> nothing
        alerts3 = decide_alerts(NOW + timedelta(minutes=30), [stream], alert_state)
        assert len(alerts3) == 0

    def test_reminder_at_6h_while_still_broken(self):
        """Still overdue at >=6h -> exactly one reminder."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        stream = _make_stream(
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        # First alert at NOW
        record = AlertRecord(
            subject=_subject("binance", "BTC/USDT", "1h"),
            problem_kind="stream_stalled",
            state="open",
            first_sent_at=NOW,
            last_sent_at=NOW,
            last_reminder_at=None,
        )
        alert_state = {(record.subject, record.problem_kind): record}

        # At +5h59m -> still inside reminder interval -> nothing
        alerts1 = decide_alerts(NOW + timedelta(hours=5, minutes=59), [stream], alert_state)
        assert len(alerts1) == 0

        # At +6h -> reminder fires
        alerts2 = decide_alerts(NOW + timedelta(hours=6), [stream], alert_state)
        assert len(alerts2) == 1
        assert alerts2[0].kind == "reminder"

        # At +6h5m -> no second reminder (last_reminder_at updated by persist, but here
        # we test the decision function which sees the old record; in real flow
        # persist_alert_outcomes would update last_reminder_at)
        # This test verifies the decision logic with the record state at +6h
        # (the updated record would have last_reminder_at = NOW+6h)

    def test_recovery_emits_exactly_one_recovered(self):
        """Stream recovers -> exactly one 'recovered' alert."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        _make_stream(
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        # Open alert record exists
        record = AlertRecord(
            subject=_subject("binance", "BTC/USDT", "1h"),
            problem_kind="stream_stalled",
            state="open",
            first_sent_at=NOW - timedelta(hours=2),
            last_sent_at=NOW - timedelta(hours=2),
            last_reminder_at=NOW - timedelta(hours=1),
        )
        alert_state = {(record.subject, record.problem_kind): record}

        # Stream is now healthy (last_closed_bar >= next_due)
        healthy_stream = _make_stream(
            last_closed_bar=next_due,  # bar arrived
            next_due=next_due,
        )
        alerts = decide_alerts(NOW, [healthy_stream], alert_state)
        assert len(alerts) == 1
        assert alerts[0].kind == "recovered"
        assert alerts[0].subject == _subject("binance", "BTC/USDT", "1h")

    def test_new_outage_after_recovery_emits_fresh_stalled(self):
        """A NEW outage after recovery emits a fresh first alert."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        stream = _make_stream(
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        # Record shows recovered state
        record = AlertRecord(
            subject=_subject("binance", "BTC/USDT", "1h"),
            problem_kind="stream_stalled",
            state="recovered",
            first_sent_at=NOW - timedelta(days=1),
            last_sent_at=NOW - timedelta(hours=12),
            last_reminder_at=NOW - timedelta(hours=10),
        )
        alert_state = {(record.subject, record.problem_kind): record}

        alerts = decide_alerts(NOW, [stream], alert_state)
        assert len(alerts) == 1
        assert alerts[0].kind == "stalled"


class TestVenueWideCollapse:
    """All streams of one venue overdue -> ONE collapsed alert (D-12)."""

    def test_24_streams_one_venue_collapses_to_one_alert(self):
        """24 streams on one venue all overdue -> single alert with count=24."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        streams = []
        for i in range(24):
            streams.append(_make_stream(
                exchange="bybit",
                instrument=f"COIN{i}/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            ))
        alerts = decide_alerts(NOW, streams, {})
        # Should be exactly ONE collapsed alert
        assert len(alerts) == 1
        alert = alerts[0]
        assert alert.kind == "stalled"
        assert alert.collapsed_count == 24
        assert alert.subject == "bybit:stream_stalled"
        assert "24 streams stale" in alert.text

    def test_healthy_venue_produces_no_alert(self):
        """A venue where streams are healthy produces no alert."""
        next_due = NOW - timedelta(minutes=5)
        streams = [
            _make_stream(
                exchange="okx", instrument="BTC/USDT", last_closed_bar=next_due, next_due=next_due
            ),
            _make_stream(
                exchange="okx", instrument="ETH/USDT", last_closed_bar=next_due, next_due=next_due
            ),
        ]
        alerts = decide_alerts(NOW, streams, {})
        assert len(alerts) == 0

    def test_mixed_collapsed_plus_individual(self):
        """One venue fully collapsed + one single overdue on another venue -> 2 alerts."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)

        # 3 streams on bybit all overdue -> collapse
        bybit_streams = [
            _make_stream(
                exchange="bybit",
                instrument=f"COIN{i}/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            )
            for i in range(3)
        ]
        # 1 stream on binance overdue -> individual
        binance_stream = _make_stream(
            exchange="binance",
            instrument="BTC/USDT",
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )

        alerts = decide_alerts(NOW, bybit_streams + [binance_stream], {})
        # Should be 2 alerts: 1 collapsed (bybit, count=3) + 1 individual (binance)
        assert len(alerts) == 2

        # Find the collapsed one
        collapsed = next(a for a in alerts if a.collapsed_count is not None)
        assert collapsed.collapsed_count == 3
        assert collapsed.subject == "bybit:stream_stalled"

        # Find the individual one
        individual = next(a for a in alerts if a.collapsed_count is None)
        assert individual.subject == "binance:BTC/USDT/1h"
        assert individual.kind == "stalled"

    def test_partial_venue_not_collapsed(self):
        """Only some streams of a venue overdue -> individual alerts, no collapse."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        streams = [
            _make_stream(
                exchange="bybit",
                instrument="BTC/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            ),
            _make_stream(
                exchange="bybit",
                instrument="ETH/USDT",
                last_closed_bar=next_due,
                next_due=next_due,
            ),  # healthy
        ]
        alerts = decide_alerts(NOW, streams, {})
        # Should be 1 individual alert (only BTC is overdue)
        assert len(alerts) == 1
        assert alerts[0].collapsed_count is None
        assert alerts[0].subject == "bybit:BTC/USDT/1h"


class TestDeterministicOrder:
    """Alerts returned in deterministic order."""

    def test_collapsed_first_then_individual_sorted(self):
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        streams = [
            _make_stream(
                exchange="binance",
                instrument="BTC/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            ),
            _make_stream(
                exchange="bybit",
                instrument="ETH/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            ),
            _make_stream(
                exchange="bybit",
                instrument="BTC/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            ),
            _make_stream(
                exchange="okx",
                instrument="SOL/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            ),
        ]
        alerts = decide_alerts(NOW, streams, {})
        # bybit has 2 streams -> collapsed; binance and okx have 1 each -> individual
        assert len(alerts) == 3
        # Collapsed first (bybit)
        assert alerts[0].collapsed_count == 2
        assert alerts[0].subject == "bybit:stream_stalled"
        # Then individual sorted by subject
        assert alerts[1].subject == "binance:BTC/USDT/1h"
        assert alerts[2].subject == "okx:SOL/USDT/1h"


class TestCooldownAndReminderEdgeCases:
    """Edge cases around cooldown and reminder boundaries."""

    def test_exactly_at_cooldown_boundary(self):
        """At exactly 1h after first alert -> still in cooldown, no reminder yet."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        stream = _make_stream(
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        record = AlertRecord(
            subject=_subject("binance", "BTC/USDT", "1h"),
            problem_kind="stream_stalled",
            state="open",
            first_sent_at=NOW,
            last_sent_at=NOW,
            last_reminder_at=None,
        )
        alert_state = {(record.subject, record.problem_kind): record}

        # Exactly at cooldown boundary (1h) but reminder is at 6h
        alerts = decide_alerts(NOW + DEFAULT_COOLDOWN, [stream], alert_state)
        assert len(alerts) == 0

    def test_reminder_resets_reminder_timer(self):
        """After a reminder fires, next reminder is 6h from THAT reminder."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        stream = _make_stream(
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        # Record shows a reminder was already sent at NOW
        record = AlertRecord(
            subject=_subject("binance", "BTC/USDT", "1h"),
            problem_kind="stream_stalled",
            state="open",
            first_sent_at=NOW - timedelta(hours=7),
            last_sent_at=NOW,
            last_reminder_at=NOW,
        )
        alert_state = {(record.subject, record.problem_kind): record}

        # At +5h59m from reminder -> no second reminder
        alerts1 = decide_alerts(NOW + timedelta(hours=5, minutes=59), [stream], alert_state)
        assert len(alerts1) == 0

        # At +6h from reminder -> second reminder
        alerts2 = decide_alerts(NOW + DEFAULT_REMINDER, [stream], alert_state)
        assert len(alerts2) == 1
        assert alerts2[0].kind == "reminder"


class TestPartialOutageFolding:
    """A second stream on the same venue within the cooldown folds into the
    existing outage instead of sending a new message (D-12)."""

    def test_second_stream_same_venue_folded_no_new_message(self):
        """Stream A alerts; stream B on same venue within cooldown → 0 new alerts.

        A healthy third stream on the same venue keeps this a partial outage
        (not a full venue collapse), so B must fold into A's existing alert.
        """
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)

        # Stream A on binance goes overdue first; stream C on the same venue is
        # healthy, so this is a partial outage — A gets an individual alert.
        stream_a = _make_stream(
            exchange="binance",
            instrument="BTC/USDT",
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        stream_c_healthy = _make_stream(
            exchange="binance",
            instrument="ADA/USDT",
            last_closed_bar=next_due,
            next_due=next_due,
        )
        alerts1 = decide_alerts(NOW, [stream_a, stream_c_healthy], {})
        assert len(alerts1) == 1
        assert alerts1[0].kind == "stalled"
        assert alerts1[0].collapsed_count is None

        # Persist stream A's open record (simulate DB write after cycle 1)
        record_a = AlertRecord(
            subject=alerts1[0].subject,
            problem_kind="stream_stalled",
            state="open",
            first_sent_at=NOW,
            last_sent_at=NOW,
            last_reminder_at=None,
        )
        alert_state = {(record_a.subject, record_a.problem_kind): record_a}

        # Cycle 2: stream A still overdue (in cooldown), stream B on SAME venue
        # also goes overdue → folded into binance's existing outage, no new message.
        # Stream C stays healthy, so no venue collapse either.
        stream_b = _make_stream(
            exchange="binance",
            instrument="ETH/USDT",
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        stream_c_still_healthy = _make_stream(
            exchange="binance",
            instrument="ADA/USDT",
            last_closed_bar=next_due,
            next_due=next_due,
        )
        alerts2 = decide_alerts(
            NOW + timedelta(minutes=30),
            [stream_a, stream_b, stream_c_still_healthy],
            alert_state,
        )
        assert len(alerts2) == 0

    def test_second_stream_different_venue_still_alerts(self):
        """A second stream on a DIFFERENT venue is independent → alerts normally."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)

        stream_a = _make_stream(
            exchange="binance",
            instrument="BTC/USDT",
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        alerts1 = decide_alerts(NOW, [stream_a], {})
        assert len(alerts1) == 1

        record_a = AlertRecord(
            subject=alerts1[0].subject,
            problem_kind="stream_stalled",
            state="open",
            first_sent_at=NOW,
            last_sent_at=NOW,
            last_reminder_at=None,
        )
        alert_state = {(record_a.subject, record_a.problem_kind): record_a}

        # Stream C on bybit (different venue) goes overdue → independent alert
        stream_c = _make_stream(
            exchange="bybit",
            instrument="SOL/USDT",
            last_closed_bar=next_due - TF_1H,
            next_due=next_due,
        )
        alerts2 = decide_alerts(NOW + timedelta(minutes=30), [stream_a, stream_c], alert_state)
        assert len(alerts2) == 1
        assert alerts2[0].subject == "bybit:SOL/USDT/1h"
        assert alerts2[0].kind == "stalled"


class TestVenueLevelRecovery:
    """Venue-level recovery: one recovered message when ALL streams on a venue
    are healthy again; partial recovery sends no venue-level message."""

    def test_venue_full_recovery_sends_one_recovered(self):
        """Venue had collapsed alert; all streams recover → one venue-level recovered."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)

        # 3 streams on bybit all overdue → collapsed alert (cycle 1)
        bybit_streams = [
            _make_stream(
                exchange="bybit",
                instrument=f"COIN{i}/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            )
            for i in range(3)
        ]
        alerts1 = decide_alerts(NOW, bybit_streams, {})
        assert len(alerts1) == 1
        assert alerts1[0].collapsed_count == 3

        # Persist the venue-level open record
        venue_record = AlertRecord(
            subject="bybit:stream_stalled",
            problem_kind="stream_stalled",
            state="open",
            first_sent_at=NOW,
            last_sent_at=NOW,
            last_reminder_at=None,
        )
        alert_state = {(venue_record.subject, venue_record.problem_kind): venue_record}

        # Cycle 2: all 3 streams healthy (bars arrived) → one venue-level recovered
        recovered_streams = [
            _make_stream(
                exchange="bybit",
                instrument=f"COIN{i}/USDT",
                last_closed_bar=next_due,  # bar arrived
                next_due=next_due,
            )
            for i in range(3)
        ]
        alerts2 = decide_alerts(NOW + timedelta(hours=1), recovered_streams, alert_state)
        assert len(alerts2) == 1
        assert alerts2[0].kind == "recovered"
        assert alerts2[0].subject == "bybit:stream_stalled"
        assert alerts2[0].collapsed_count == 3
        assert "recovered" in alerts2[0].text.lower()

    def test_venue_partial_recovery_no_message(self):
        """Venue had collapsed alert; 2 of 3 recover, 1 still down → no msg."""
        next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)

        bybit_streams = [
            _make_stream(
                exchange="bybit",
                instrument=f"COIN{i}/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            )
            for i in range(3)
        ]
        alerts1 = decide_alerts(NOW, bybit_streams, {})
        assert len(alerts1) == 1
        assert alerts1[0].collapsed_count == 3

        venue_record = AlertRecord(
            subject="bybit:stream_stalled",
            problem_kind="stream_stalled",
            state="open",
            first_sent_at=NOW,
            last_sent_at=NOW,
            last_reminder_at=None,
        )
        alert_state = {(venue_record.subject, venue_record.problem_kind): venue_record}

        # Cycle 2: COIN0 recovered, COIN1 recovered, COIN2 still overdue
        mixed_streams = [
            _make_stream(
                exchange="bybit",
                instrument="COIN0/USDT",
                last_closed_bar=next_due,
                next_due=next_due,
            ),
            _make_stream(
                exchange="bybit",
                instrument="COIN1/USDT",
                last_closed_bar=next_due,
                next_due=next_due,
            ),
            _make_stream(
                exchange="bybit",
                instrument="COIN2/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            ),
        ]
        alerts2 = decide_alerts(NOW + timedelta(hours=1), mixed_streams, alert_state)
        # Venue still has an open alert → COIN2 folded, no venue recovery message
        assert len(alerts2) == 0


class TestCollapsedOutageLifecycle:
    """A venue-wide collapse emits ONE stalled alert; the cooldown then
    suppresses repeats; a reminder fires at 6h while it is still down; one
    recovery message when no stream on the venue is overdue; partial
    recovery sends no message."""

    def _collapsed_streams(self, count=3, next_due=None):
        if next_due is None:
            next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        return [
            _make_stream(
                exchange="bybit",
                instrument=f"COIN{i}/USDT",
                last_closed_bar=next_due - TF_1H,
                next_due=next_due,
            )
            for i in range(count)
        ]

    def _venue_record(self, first_sent_at, last_reminder_at=None):
        return AlertRecord(
            subject="bybit:stream_stalled",
            problem_kind="stream_stalled",
            state="open",
            first_sent_at=first_sent_at,
            last_sent_at=first_sent_at,
            last_reminder_at=last_reminder_at,
        )

    def test_collapsed_outage_emits_one_stalled_then_silent_cooldown(self):
        """Cycle 1: one collapsed 'stalled'. Cycle 2 (+5min): nothing
        (cooldown), cycle 2b (+30min): still nothing."""
        streams = self._collapsed_streams(count=3)
        alerts1 = decide_alerts(NOW, streams, {})
        assert len(alerts1) == 1
        assert alerts1[0].kind == "stalled"
        assert alerts1[0].subject == "bybit:stream_stalled"
        assert alerts1[0].collapsed_count == 3

        record = self._venue_record(NOW)
        alert_state = {(record.subject, record.problem_kind): record}

        alerts2 = decide_alerts(NOW + timedelta(minutes=5), streams, alert_state)
        assert alerts2 == []

        alerts2b = decide_alerts(NOW + timedelta(minutes=30), streams, alert_state)
        assert alerts2b == []

    def test_collapsed_outage_reminder_at_6h(self):
        """Still fully down at +6h -> exactly one 'reminder' for the venue."""
        streams = self._collapsed_streams(count=3)
        record = self._venue_record(NOW)
        alert_state = {(record.subject, record.problem_kind): record}

        # +5h59m -> nothing (inside the reminder interval)
        alerts1 = decide_alerts(NOW + timedelta(hours=5, minutes=59), streams, alert_state)
        assert alerts1 == []

        # +6h -> one reminder
        alerts2 = decide_alerts(NOW + timedelta(hours=6), streams, alert_state)
        assert len(alerts2) == 1
        assert alerts2[0].kind == "reminder"
        assert alerts2[0].subject == "bybit:stream_stalled"

    def test_collapsed_outage_reminder_every_6h_from_last_reminder(self):
        """After a reminder (last_reminder_at set), the next fires 6h later."""
        streams = self._collapsed_streams(count=3)
        record = self._venue_record(NOW, last_reminder_at=NOW + timedelta(hours=6))
        alert_state = {(record.subject, record.problem_kind): record}

        # +12h from first_sent: (now - last_reminder) = 6h -> reminder
        alerts1 = decide_alerts(NOW + timedelta(hours=12), streams, alert_state)
        assert len(alerts1) == 1
        assert alerts1[0].kind == "reminder"

        # Simulate the reminder that fired at +12h (last_reminder_at set),
        # then +12h5m is inside the interval since last_reminder_at -> nothing
        record2 = self._venue_record(NOW, last_reminder_at=NOW + timedelta(hours=12))
        alert_state2 = {(record2.subject, record2.problem_kind): record2}
        alerts2 = decide_alerts(NOW + timedelta(hours=12, minutes=5), streams, alert_state2)
        assert alerts2 == []

    def test_collapsed_outage_recovery_when_venue_clear(self):
        """Venue had a collapsed outage; all streams healthy -> one
        'recovered' for the venue subject."""
        streams = self._collapsed_streams(count=3)
        alerts1 = decide_alerts(NOW, streams, {})
        assert len(alerts1) == 1

        record = self._venue_record(NOW)
        alert_state = {(record.subject, record.problem_kind): record}

        # All streams healthy again (bars arrived)
        healthy = [
            _make_stream(
                exchange="bybit",
                instrument=f"COIN{i}/USDT",
                last_closed_bar=NOW,
                next_due=NOW,
            )
            for i in range(3)
        ]
        alerts2 = decide_alerts(NOW + timedelta(hours=1), healthy, alert_state)
        assert len(alerts2) == 1
        assert alerts2[0].kind == "recovered"
        assert alerts2[0].subject == "bybit:stream_stalled"
        assert alerts2[0].collapsed_count == 3

    def test_collapsed_outage_partial_recovery_no_message(self):
        """2 of 3 streams recovered, 1 still overdue -> no message."""
        record = self._venue_record(NOW)
        alert_state = {(record.subject, record.problem_kind): record}

        still_down_next_due = NOW - OVERDUE_GRACE - timedelta(minutes=5)
        mixed = [
            _make_stream(
                exchange="bybit",
                instrument="COIN0/USDT",
                last_closed_bar=NOW,
                next_due=NOW,
            ),
            _make_stream(
                exchange="bybit",
                instrument="COIN1/USDT",
                last_closed_bar=NOW,
                next_due=NOW,
            ),
            _make_stream(
                exchange="bybit",
                instrument="COIN2/USDT",
                last_closed_bar=still_down_next_due - TF_1H,
                next_due=still_down_next_due,
            ),
        ]
        alerts = decide_alerts(NOW + timedelta(hours=1), mixed, alert_state)
        assert alerts == []

    def test_new_stream_on_venue_joins_collapsed_outage_without_new_message(self):
        """A stream that goes overdue only after the venue collapse was sent
        folds into the venue outage (no new message)."""
        streams = self._collapsed_streams(count=3)
        alerts1 = decide_alerts(NOW, streams, {})
        assert len(alerts1) == 1
        record = self._venue_record(NOW)
        alert_state = {(record.subject, record.problem_kind): record}

        # A 4th stream on the same venue also goes overdue
        late_join = _make_stream(
            exchange="bybit",
            instrument="COIN9/USDT",
            last_closed_bar=NOW - OVERDUE_GRACE - timedelta(minutes=5) - TF_1H,
            next_due=NOW - OVERDUE_GRACE - timedelta(minutes=5),
        )
        alerts2 = decide_alerts(NOW + timedelta(minutes=5), streams + [late_join], alert_state)
        assert alerts2 == []
