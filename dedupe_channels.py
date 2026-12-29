#!/usr/bin/env python3
"""Deduplicate media in tgcf destination channels. Dry-run by default.

Keeps the earliest copy (lowest message id) of each file in each
destination channel and reports/deletes later duplicates.
Only media messages are considered; text-only messages are untouched.
Logs contain counts only -- no channel names, file names or captions,
so it is safe to run in the public runner repo's Actions.

Env: API_ID, API_HASH, SESSION_STRING (same secrets as tgcf-runner),
     DEDUPE_DELETE=1 to actually delete (default: dry-run report),
     DEDUPE_SINCE=YYYY-MM-DD window start (default 2026-11-20, when the
     offsets stalled; duplicate copies were all posted after that, so
     scanning older history is unnecessary. Set 1970-01-01 for full).
Config: tgcf.config.json in cwd (destinations taken from forwards[].dest).
"""
import asyncio
import hashlib
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession
from telethon.tl.types import DocumentAttributeFilename, DocumentAttributeVideo, DocumentAttributeAudio


def media_key(msg):
    """Stable identity for a media message, or None for text-only."""
    media = msg.media
    if media is None:
        return None
    doc = getattr(media, "document", None)
    if doc is not None:
        name = ""
        extra = ""
        for attr in doc.attributes or []:
            if isinstance(attr, DocumentAttributeFilename):
                name = attr.file_name or ""
            elif isinstance(attr, (DocumentAttributeVideo, DocumentAttributeAudio)):
                extra = f"{getattr(attr, 'duration', '')}x{getattr(attr, 'w', '')}x{getattr(attr, 'h', '')}"
        # document.id is preserved when tgcf re-sends the same media;
        # name+size+mime is the fallback identity if ids differ.
        cap = hashlib.sha256((msg.text or "").encode()).hexdigest()[:16]
        return ("doc", doc.id, doc.mime_type, doc.size, name, extra, cap)
    photo = getattr(media, "photo", None)
    if photo is not None:
        sizes = tuple(sorted((s.w, s.h, getattr(s, "size", 0)) for s in photo.sizes if hasattr(s, "w")))
        cap = hashlib.sha256((msg.text or "").encode()).hexdigest()[:16]
        return ("photo", photo.id, sizes, cap)
    return ("other", type(media).__name__, hashlib.sha256((msg.text or "").encode()).hexdigest())


def plan_deletions(messages):
    """messages: iterable of objects with .id and media_key-able shape.
    Returns (keep_count, [ids to delete]) keeping earliest per key."""
    seen = {}
    delete = []
    for msg in sorted(messages, key=lambda m: m.id):
        key = media_key(msg)
        if key is None:
            continue
        # Primary identity: media id. Fallback identity ignores the id so
        # re-uploaded copies of the same file still match.
        primary = key[:2]
        fallback = (key[0],) + key[2:]
        if primary in seen or fallback in seen:
            delete.append(msg.id)
        else:
            seen[primary] = msg.id
            seen[fallback] = msg.id
    return len(seen) // 2, delete


async def main():
    delete_mode = os.environ.get("DEDUPE_DELETE") == "1"
    since = datetime.fromisoformat(os.environ.get("DEDUPE_SINCE", "2026-11-20")).replace(tzinfo=timezone.utc)
    cfg = json.load(open("tgcf.config.json"))
    dests = sorted({d for f in cfg.get("forwards", []) for d in (f.get("dest") or [])})
    print(f"destinations: {len(dests)}  mode: {'DELETE' if delete_mode else 'dry-run'}  since: {since.date()}", flush=True)
    client = TelegramClient(
        StringSession(os.environ["SESSION_STRING"]),
        int(os.environ["API_ID"]),
        os.environ["API_HASH"],
    )
    await client.start()
    total_dupes = 0
    for i, dest in enumerate(dests, 1):
        entity = await client.get_entity(dest)
        msgs = []
        async for m in client.iter_messages(entity):  # newest first
            if m.date and m.date < since:
                break
            msgs.append(m)
            if len(msgs) % 5000 == 0:
                print(f"dest {i}/{len(dests)}: scanned {len(msgs)}...", flush=True)
        media = [m for m in msgs if m.media is not None]
        keep, delete_ids = plan_deletions(media)
        total_dupes += len(delete_ids)
        print(f"dest {i}/{len(dests)}: messages={len(msgs)} media={len(media)} "
              f"unique_files={keep} duplicate_copies={len(delete_ids)}", flush=True)
        if delete_mode and delete_ids:
            for j in range(0, len(delete_ids), 100):
                batch = delete_ids[j:j + 100]
                while True:
                    try:
                        await client.delete_messages(entity, batch)
                        break
                    except FloodWaitError as e:
                        print(f"  flood wait {e.seconds}s")
                        await asyncio.sleep(e.seconds + 5)
                print(f"  deleted {min(j + 100, len(delete_ids))}/{len(delete_ids)}")
    print(f"TOTAL duplicate copies: {total_dupes}")
    if not delete_mode:
        print("dry-run only; set DEDUPE_DELETE=1 to delete")
    await client.disconnect()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
