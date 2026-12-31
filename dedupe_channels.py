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
     offsets stalled. Set 1970-01-01 for the entire history),
     DEDUPE_WRITE_INDEX=1 to (re)write dedupe-index.log with the hashed
     identities of all kept files, unioned with any existing index, for
     tgcf's pre-forward duplicate check (tgcf/dedupe_index.py). The index
     is rewritten after EACH destination, so a cancelled/timed-out run
     loses at most the destination in progress (the workflow commits it
     periodically, like the forward offsets),
     DEDUPE_DESTS=1,5 to scan only those destinations (1-based, in sorted
     order; default all). Split full-history scans per destination so
     forwarding runs are never blocked for hours.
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


def key_hashes(key):
    """Identity hashes for a media_key tuple: primary (media id),
    fallback (file properties, caption ignored -- match the file, not
    the caption), and the legacy caption-inclusive fallback so index
    lines seeded before the caption was dropped still match."""
    if key is None:
        return ()
    primary = key[:2]
    legacy = (key[0],) + key[2:]
    if key[0] == "other":
        parts = (primary, legacy)
    else:
        fallback = (key[0],) + key[2:-1]  # drop caption hash (last field)
        parts = (primary, fallback, legacy)
    return tuple(
        hashlib.sha256(repr(part).encode()).hexdigest()[:16] for part in parts
    )


def plan_deletions(id_keys):
    """id_keys: iterable of (message_id, media_key) for media messages.
    Returns (keep_count, [ids to delete], {identity hashes of kept files})
    keeping the earliest copy per identity."""
    seen = set()
    delete = []
    hashes = set()
    keep = 0
    for msg_id, key in sorted(id_keys):
        # Primary identity: media id. Fallback identity ignores the id so
        # re-uploaded copies of the same file still match.
        primary = key[:2]
        # Caption-blind fallback: match the file, not the caption.
        fallback = (key[0],) + key[2:] if key[0] == "other" else (key[0],) + key[2:-1]
        if primary in seen or fallback in seen:
            delete.append(msg_id)
        else:
            seen.add(primary)
            seen.add(fallback)
            hashes.update(key_hashes(key))
            keep += 1
    return keep, delete, hashes


async def main():
    delete_mode = os.environ.get("DEDUPE_DELETE") == "1"
    since = datetime.fromisoformat(os.environ.get("DEDUPE_SINCE", "2026-11-20")).replace(tzinfo=timezone.utc)
    cfg = json.load(open("tgcf.config.json"))
    all_dests = sorted({d for f in cfg.get("forwards", []) for d in (f.get("dest") or [])})
    only = os.environ.get("DEDUPE_DESTS", "").strip()
    if only:
        picked = [int(x) for x in only.split(",") if x.strip()]
        dests = [(i, all_dests[i - 1]) for i in picked]
    else:
        dests = list(enumerate(all_dests, 1))
    print(f"destinations: {[i for i, _ in dests]} of {len(all_dests)}  mode: {'DELETE' if delete_mode else 'dry-run'}  since: {since.date()}", flush=True)
    client = TelegramClient(
        StringSession(os.environ["SESSION_STRING"]),
        int(os.environ["API_ID"]),
        os.environ["API_HASH"],
    )
    await client.start()
    write_index = os.environ.get("DEDUPE_WRITE_INDEX") == "1"
    # Index is split per destination (dedupe-index-<dest>.log, hash-only
    # lines): the single file outgrew GitHub's 100 MB limit. Union with
    # existing hashes (tgcf-appended sends, manually deleted files that
    # must not be re-forwarded) from the per-dest file and any legacy
    # single-file lines for this destination.
    legacy = {}
    if write_index and os.path.exists("dedupe-index.log"):
        with open("dedupe-index.log", encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2:
                    legacy.setdefault(parts[0], set()).add(parts[1])
        print(f"legacy index: {sum(len(v) for v in legacy.values())} lines", flush=True)
    total_dupes = 0
    for i, dest in dests:
        entity = await client.get_entity(dest)
        total = (await client.get_messages(entity, limit=0)).total
        print(f"dest {i}/{len(all_dests)}: channel_total_messages={total}", flush=True)
        # Keep only (id, key) tuples, not whole Message objects, so a
        # full-history scan of a large channel stays light on memory.
        id_keys = []
        scanned = 0
        async for m in client.iter_messages(entity):  # newest first
            if m.date and m.date < since:
                break
            scanned += 1
            if m.media is not None:
                key = media_key(m)
                if key is not None:
                    id_keys.append((m.id, key))
            if scanned % 5000 == 0:
                print(f"dest {i}/{len(all_dests)}: scanned {scanned}...", flush=True)
        keep, delete_ids, hashes = plan_deletions(id_keys)
        total_dupes += len(delete_ids)
        print(f"dest {i}/{len(all_dests)}: messages={scanned} media={len(id_keys)} "
              f"unique_files={keep} duplicate_copies={len(delete_ids)}", flush=True)
        if write_index:
            dest_hashes = set(hashes) | legacy.get(str(dest), set())
            fn = f"dedupe-index-{dest}.log"
            if os.path.exists(fn):
                with open(fn, encoding="utf-8") as f:
                    dest_hashes |= {ln.strip() for ln in f if len(ln.split()) == 1}
            # Checkpoint after each destination so the workflow's
            # periodic committer can push it long before the run ends.
            with open(fn, "w", encoding="utf-8") as f:
                for h in sorted(dest_hashes):
                    f.write(h + "\n")
            print(f"index checkpoint after dest {i}: {len(dest_hashes)} hashes in {fn}", flush=True)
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
