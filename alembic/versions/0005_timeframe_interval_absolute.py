"""timeframe_interval: '1d' as an absolute 24 hours

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08

WR-03: the Python contract maps '1d' to ``timedelta(days=1)`` (always 86 400 s),
but ``timestamptz + interval '1 day'`` advances a *calendar* day in the session
timezone, i.e. 23 h/25 h across a DST transition for a DST-observing session
zone. Replace the function so '1d' is the absolute ``interval '24 hours'``, which
is always added as 86 400 s regardless of session timezone.

0003 is left untouched — it may already be applied. ``CREATE OR REPLACE FUNCTION``
keeps the existing ownership and ACL, so the ingest/app EXECUTE grants from 0003
survive the replacement.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ABSOLUTE = """
    CREATE OR REPLACE FUNCTION public.timeframe_interval(tf text) RETURNS interval
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
        SELECT CASE tf WHEN '1h' THEN interval '1 hour'
                       WHEN '4h' THEN interval '4 hours'
                       WHEN '1d' THEN interval '24 hours' END
    $$
"""

_CALENDAR = """
    CREATE OR REPLACE FUNCTION public.timeframe_interval(tf text) RETURNS interval
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
        SELECT CASE tf WHEN '1h' THEN interval '1 hour'
                       WHEN '4h' THEN interval '4 hours'
                       WHEN '1d' THEN interval '1 day' END
    $$
"""


def upgrade() -> None:
    op.execute(_ABSOLUTE)


def downgrade() -> None:
    op.execute(_CALENDAR)
