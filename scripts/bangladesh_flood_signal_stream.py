#!/usr/bin/env python3
"""
bangladesh_flood_signal_stream.py — live Telegram streaming listener.

The batch pipeline (``bangladesh_flood_signal_pipeline.py``) backfills an
event window; this script is its always-on counterpart: a Telethon
``events.NewMessage`` listener over the watchlist's Telegram channels that
appends flood-relevant messages to the shared signal store as they arrive.

Outputs (both consumed by the v3 operator console and ``--map-only``):
    outputs/stream_signals.jsonl   — one signal dict per line, append-only
    outputs/telegram_lastrun.txt   — heartbeat; drives the dashboard's
                                     pipeline-freshness footer

Prerequisites
-------------
  * TELEGRAM_API_ID / TELEGRAM_API_HASH  (https://my.telegram.org)
  * one-time login:  python app_v3.py --telegram-login
  * telegram rows in scripts/flood_channels_watchlist.csv

Run (until Ctrl+C):
    python bangladesh_flood_signal_stream.py

Scope: Telegram only. Bluesky firehose is pointless from this network (the
public AppView IP-blocks us) and Mastodon public SSE streams need per-instance
tokens — extend here if either unblocks.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import bangladesh_flood_signal_pipeline as pipeline
from app_helpers import is_flood_relevant
from flood_channels_watchlist import telegram_channels

OUT_DIR = SCRIPTS / "outputs"
STREAM_FILE = OUT_DIR / "stream_signals.jsonl"
HEARTBEAT = OUT_DIR / "telegram_lastrun.txt"


def _beat() -> None:
    HEARTBEAT.write_text(
        dt.datetime.now(dt.timezone.utc).isoformat(), encoding="utf-8")


def main() -> int:
    api_id = os.getenv("TELEGRAM_API_ID")
    api_hash = os.getenv("TELEGRAM_API_HASH")
    if not (api_id and api_hash):
        print("Set TELEGRAM_API_ID and TELEGRAM_API_HASH first "
              "(https://my.telegram.org).")
        return 1
    channels = telegram_channels()
    if not channels:
        print("No telegram rows in scripts/flood_channels_watchlist.csv — "
              "nothing to stream.")
        return 1
    try:
        from telethon import TelegramClient, events
    except ImportError:
        print("telethon is not installed — `uv add telethon`.")
        return 1
    session = pipeline.TELEGRAM_SESSION
    if not session.with_suffix(".session").exists():
        print("No Telethon session — run `python app_v3.py --telegram-login` "
              "once (interactive).")
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(session), int(api_id), api_hash)

    @client.on(events.NewMessage(chats=channels))
    async def on_message(event) -> None:  # noqa: ANN001 - telethon event type
        text = event.message.message or ""
        if not text or not is_flood_relevant(text):
            _beat()  # still alive, just nothing relevant
            return
        chat = await event.get_chat()
        username = getattr(chat, "username", None) or str(event.chat_id)
        geo = getattr(event.message, "geo", None)
        sig = {
            "source": f"telegram:@{username}",
            "title": text.replace("\n", " ")[:140],
            "url": f"https://t.me/{username}/{event.message.id}",
            "date": event.message.date.isoformat(),
            "publisher": f"@{username}",
            "snippet": text[:500],
            "lat": getattr(geo, "lat", None),
            "lon": getattr(geo, "long", None),
            "ingested_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        with STREAM_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(sig, ensure_ascii=False) + "\n")
        _beat()
        print(f"[{sig['date'][:19]}] @{username}: {sig['title'][:80]}")

    with client:
        print(f"Streaming {len(channels)} channel(s): {', '.join(channels)}")
        print(f"Appending to {STREAM_FILE} — Ctrl+C to stop.")
        _beat()
        client.run_until_disconnected()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nStream stopped.")
