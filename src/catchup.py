"""Reconcile papers dropped while the computer was off.

Slack is the durable queue: on startup (and callable on a timer) we read channel
history since the last-processed timestamp and run anything we missed through the
same handler the live listener uses.
"""
from __future__ import annotations

from .config import CONFIG
from . import slack_listener as sl

LOOKBACK_DAYS = 7


def run_catchup(client) -> int:
    channel = CONFIG["slack"].get("channel_id")
    if not channel:
        return 0
    last_ts = sl.load_state().get("last_ts", "0")
    # Look back past the cursor: a live message can move it past an older one
    # that was missed while the network was down. The marker reaction dedups.
    oldest = str(max(0.0, float(last_ts) - LOOKBACK_DAYS * 86400))

    processed = 0
    cursor = None
    pending: list[dict] = []
    while True:
        resp = client.conversations_history(
            channel=channel, oldest=oldest, limit=200, cursor=cursor
        )
        pending.extend(resp.get("messages", []))
        cursor = (resp.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            break

    for msg in sorted(pending, key=lambda m: float(m.get("ts", "0"))):
        if msg.get("bot_id"):
            continue
        # Reaction marker means we already processed it.
        if any(r.get("name") == sl.MARKER for r in (msg.get("reactions") or [])):
            continue
        msg = {**msg, "channel": channel}
        sl.handle_event(client, msg)
        processed += 1
    return processed


def main() -> None:
    """Standalone catch-up (the listener also runs this hourly). Builds a Web-API-only
    Slack client (no Socket Mode) and reconciles anything the live listener missed.
    Safe to run alongside the listener: the MARKER reaction dedups already-processed
    messages, and note writes are idempotent."""
    import logging

    from slack_bolt import App

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = App(token=sl._bot_token())
    n = run_catchup(app.client)
    logging.info("periodic catchup processed %d message(s)", n)


if __name__ == "__main__":
    main()
