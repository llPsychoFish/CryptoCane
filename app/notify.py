"""Telegram health alerts + Healthchecks progress ping (D-13/D-14).

This module implements one-way alert delivery that must NEVER crash the ingest
or jobs worker. All failure paths are logged (generic messages only) and return
False — no exception is ever raised.

Capability secrets (V14 information disclosure mitigation):
- TELEGRAM_BOT_TOKEN: the bot token, read only from Settings (never logged)
- TELEGRAM_CHAT_ID: the owner's chat id, read only from Settings (never logged)
- HEALTHCHECKS_PING_URL: the dead-man's switch ping URL (capability secret)

The token-bearing Telegram URL (https://api.telegram.org/bot{token}/sendMessage)
is NEVER logged. Log messages are generic and contain no secret material.

Error policy (explicit, branch by branch):
- HTTP 429 (flood control): read `parameters.retry_after`, sleep exactly that many
  seconds, then retry (counts against TELEGRAM_MAX_ATTEMPTS). If retry_after is
  missing/malformed, fall back to bounded exponential backoff (2 ** attempt).
- HTTP 5xx: bounded exponential backoff (2 ** attempt), retry up to cap.
- Network/transport errors (httpx.TransportError — timeouts, connection errors,
  protocol errors): bounded exponential backoff (2 ** attempt), retry up to cap.
- Any other 4xx (400, 401, 403, 404 — bad token, wrong chat, etc.): do NOT retry;
  log loudly at ERROR with the status code and Telegram's description; return
  False after a single attempt.
- 2xx with `ok: false` or any other unexpected response: log loudly, return
  False (no retry).

All paths return False and NEVER raise — a failed alert must not crash ingest
(D-13).

The retry loop uses an INJECTABLE `sleep` callable (default: asyncio.sleep) so
tests can record delays instead of waiting (pattern from
app.ingest.adapters.call_with_retry). The httpx client is also injectable for
mock-transport testing.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import httpx

logger = logging.getLogger(__name__)

# Module constants
TELEGRAM_MAX_ATTEMPTS = 4
PING_THROTTLE_SECONDS = 60
TELEGRAM_API_BASE = "https://api.telegram.org/bot"


async def send_telegram(
    client: httpx.AsyncClient,
    token: str,
    chat_id: str,
    text: str,
    *,
    sleep: Callable[[float], asyncio.coroutine] | None = None,
) -> bool:
    """Send a Telegram message to the owner's chat.

    Args:
        client: httpx.AsyncClient (injectable for testing with MockTransport).
        token: Bot token from Settings (TELEGRAM_BOT_TOKEN). Never logged.
        chat_id: Owner's chat id from Settings (TELEGRAM_CHAT_ID). Never logged.
        text: Message text (truncated to 4096 chars per Telegram hard limit).
        sleep: Injectable async sleep callable for testing (default: asyncio.sleep).

    Returns:
        True on success (2xx with ok=true), False on any failure.
        Never raises — delivery failures are logged and swallowed (D-13).
    """
    if sleep is None:
        sleep = asyncio.sleep

    # Telegram hard limit: 1-4096 characters
    body = text if len(text) <= 4096 else text[:4090] + "…"

    url = f"{TELEGRAM_API_BASE}{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": body}

    for attempt in range(TELEGRAM_MAX_ATTEMPTS):
        try:
            resp = await client.post(url, json=payload, timeout=30.0)

            if resp.status_code == 429:
                # Flood control — honor retry_after exactly
                retry_after = 5  # fallback
                try:
                    data = resp.json()
                    params = data.get("parameters", {})
                    if "retry_after" in params:
                        retry_after = int(params["retry_after"])
                except (ValueError, TypeError, KeyError):
                    pass  # use fallback

                if attempt < TELEGRAM_MAX_ATTEMPTS - 1:
                    logger.warning(
                        "Telegram 429 received, sleeping %ds (attempt %d/%d)",
                        retry_after,
                        attempt + 1,
                        TELEGRAM_MAX_ATTEMPTS,
                    )
                    await sleep(retry_after)
                    continue
                # Last attempt, log and fail
                logger.error(
                    "Telegram 429 after %d attempts",
                    TELEGRAM_MAX_ATTEMPTS,
                )
                return False

            if 500 <= resp.status_code < 600:
                # Server error — bounded exponential backoff
                if attempt < TELEGRAM_MAX_ATTEMPTS - 1:
                    delay = 2 ** attempt
                    logger.warning(
                        "Telegram HTTP %d (attempt %d/%d), backing off %ds",
                        resp.status_code,
                        attempt + 1,
                        TELEGRAM_MAX_ATTEMPTS,
                        delay,
                    )
                    await sleep(delay)
                    continue
                # Last attempt, log and fail
                logger.error(
                    "Telegram HTTP %d after %d attempts",
                    resp.status_code,
                    TELEGRAM_MAX_ATTEMPTS,
                )
                return False

            # 2xx or non-5xx, non-429
            if resp.status_code == 200:
                try:
                    data = resp.json()
                    if data.get("ok") is True:
                        return True
                    # 2xx but ok=false — log and fail
                    desc = data.get("description", "unknown error")
                    logger.error(
                        "Telegram API returned ok=false: %s (status %d)",
                        desc,
                        resp.status_code,
                    )
                    return False
                except (ValueError, TypeError):
                    logger.error(
                        "Telegram response not valid JSON (status %d)",
                        resp.status_code,
                    )
                    return False

            # Other 4xx (400, 401, 403, 404, etc.) — do NOT retry, log loudly
            if 400 <= resp.status_code < 500 and resp.status_code != 429:
                try:
                    data = resp.json()
                    desc = data.get("description", "unknown error")
                except (ValueError, TypeError):
                    desc = f"HTTP {resp.status_code}"
                logger.error(
                    "Telegram HTTP %d (non-retryable): %s",
                    resp.status_code,
                    desc,
                )
                return False

            # Any other status — log and fail
            logger.error(
                "Telegram unexpected status %d",
                resp.status_code,
            )
            return False

        except httpx.TransportError as exc:
            # Network/transport error (timeout, connection error, protocol error)
            delay = 2 ** attempt
            logger.warning(
                "Telegram transport error (attempt %d/%d): %r, backing off %ds",
                attempt + 1,
                TELEGRAM_MAX_ATTEMPTS,
                exc,
                delay,
            )
            if attempt < TELEGRAM_MAX_ATTEMPTS - 1:
                await sleep(delay)
                continue
            # Last attempt failed
            logger.error(
                "Telegram transport error after %d attempts: %r",
                TELEGRAM_MAX_ATTEMPTS,
                exc,
            )
            return False

        except Exception as exc:  # noqa: BLE001 — a failed alert must never crash ingest
            logger.error("Telegram unexpected error: %r", exc)
            return False

    # Exhausted all attempts (only reachable via 429 or 5xx loops)
    logger.error("Telegram send failed after %d attempts", TELEGRAM_MAX_ATTEMPTS)
    return False


async def verify_telegram_config(
    client: httpx.AsyncClient,
    token: str,
    chat_id: str,
    *,
    sleep: Callable[[float], asyncio.coroutine] | None = None,
) -> None:
    """Startup gate: send a test message and raise on failure (D-13).

    A bad token or chat id must fail loudly at worker startup so the operator
    knows immediately. The error message names the failure kind but NEVER
    includes the token or token-bearing URL.

    Args:
        client: httpx.AsyncClient (injectable for testing).
        token: Bot token from Settings.
        chat_id: Owner's chat id from Settings.
        sleep: Injectable sleep callable.

    Raises:
        RuntimeError: if the test message fails to send.
    """
    test_text = "CryptoCane health alerts: startup test message"
    ok = await send_telegram(client, token, chat_id, test_text, sleep=sleep)
    if not ok:
        raise RuntimeError(
            "Telegram startup test failed — check bot token and "
            "chat id (bot must be started by owner)"
        )


async def ping_progress(
    client: httpx.AsyncClient,
    ping_url: str | None,
    throttle_state: dict[str, float],
    now: float,
    *,
    sleep: Callable[[float], asyncio.coroutine] | None = None,
) -> None:
    """Ping Healthchecks.io dead-man's switch on real progress (D-14).

    Returns immediately if ping_url is None (not configured). Throttled to at
    most once per PING_THROTTLE_SECONDS (60 seconds). Any exception is logged
    and swallowed — a ping failure is never fatal.

    The ping URL is a capability secret and is NEVER logged.

    Args:
        client: httpx.AsyncClient (injectable for testing).
        ping_url: Healthchecks ping URL from Settings (HEALTHCHECKS_PING_URL).
        throttle_state: Dict with key "last" holding the last successful ping
            timestamp (monotonic or wall-clock seconds). Updated on success.
        now: Current timestamp in same units as throttle_state["last"].
        sleep: Injectable sleep callable (not used but kept for symmetry).
    """
    if sleep is None:
        sleep = asyncio.sleep

    if not ping_url:
        return

    last_ping = throttle_state.get("last", -1e18)
    if now - last_ping < PING_THROTTLE_SECONDS:
        return

    try:
        await client.get(ping_url, timeout=10.0)
        throttle_state["last"] = now
    except Exception as exc:  # noqa: BLE001 — dead-man ping failure is logged, never fatal
        logger.warning("Dead-man ping failed: %r", exc)