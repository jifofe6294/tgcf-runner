#!/usr/bin/env python3
"""Missing-only backfill DRY-RUN. Sends nothing, deletes nothing.

For each span in backfill_spans.json (source ids skipped by the
2026-12-27 offset jump), count eligible media (same file filter as
tgcf) that is NOT already present in the destination channel, using
the same media identity as dedupe_channels.py. Counts only in logs:
no channel names, file names or captions.
"""
import asyncio
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

from telethon import TelegramClient
from telethon.sessions import StringSession

from dedupe_channels import media_key

# tgcf FileType guess order (tgcf/plugins/__init__.py)
TYPE_ORDER = ["audio", "gif", "video", "video_note", "sticker",
              "contact", "photo", "document"]


def file_type(msg):
    for t in TYPE_ORDER:
        if getattr(msg, t, None):
            return t
    return "nofile"


def eligible(msg, rule):
    ft = file_type(msg)
    if ft in rule.get("blacklist", []):
        return None
    wl = rule.get("whitelist", [])
    if wl and ft not in wl:
        return None
    return ft


def keys_of(msg):
    key = media_key(msg)
    if key is None:
        return None, None
    return key[:2], (key[0],) + key[2:]


async def main():
    spans = json.load(open("backfill_spans.json"))["spans"]
    # A skipped-span file can only already exist in a destination if it
    # was delivered after the Nov 20 stall, so bound the dest scan there.
    since = datetime.fromisoformat(os.environ.get("DEDUPE_SINCE", "2026-11-20")).replace(tzinfo=timezone.utc)
    dest_ids = sorted({d for s in spans for d in s["dest"]})
    print(f"spans: {len(spans)}  destinations: {len(dest_ids)}  mode: dry-run (no sending)", flush=True)
    client = TelegramClient(StringSession(os.environ["SESSION_STRING"]),
                            int(os.environ["API_ID"]), os.environ["API_HASH"])
    await client.start()
    # Alternate accounts: some sources are only accessible to them
    # (tgcf rotates accounts for the same reason). Used when a span
    # scans zero messages on the primary account.
    alt_clients = []
    for var in ("SESSION_STRING_2", "SESSION_STRING_3"):
        if os.environ.get(var):
            c = TelegramClient(StringSession(os.environ[var]),
                               int(os.environ["API_ID"]), os.environ["API_HASH"])
            await c.start()
            alt_clients.append(c)
    # Populate each session's entity cache (access hashes for private
    # channels); without this, get_entity(-100...) can resolve to an
    # empty history for sources the account can actually read.
    for acct, cl in enumerate([client] + alt_clients, 1):
        dialogs = await cl.get_dialogs()
        print(f"account {acct}: {len(dialogs)} dialogs", flush=True)

    if os.environ.get("PROBE_SPANS"):
        # Diagnose spans that scan zero: what can each account see?
        for i in [int(x) for x in os.environ["PROBE_SPANS"].split(",")]:
            span = spans[i - 1]
            for acct, cl in enumerate([client] + alt_clients, 1):
                try:
                    src = await cl.get_entity(span["source"])
                    latest = await cl.get_messages(src, limit=1)
                    latest_id = latest[0].id if latest else None
                    sample_ids = [span["from_offset"] + 1,
                                  (span["from_offset"] + span["to_offset"]) // 2,
                                  span["to_offset"]]
                    found = await cl.get_messages(src, ids=sample_ids)
                    found_ids = [m.id if m else None for m in found]
                    print(f"probe span {i} account {acct}: type={type(src).__name__} "
                          f"broadcast={getattr(src, 'broadcast', None)} "
                          f"megagroup={getattr(src, 'megagroup', None)} "
                          f"latest_id={latest_id} sample_found={found_ids}", flush=True)
                except Exception as e:
                    print(f"probe span {i} account {acct}: {type(e).__name__}", flush=True)
        await client.disconnect()
        for c in alt_clients:
            await c.disconnect()
        return


    # Existing media identity per destination.
    existing = {}
    for i, dest in enumerate(dest_ids, 1):
        entity = await client.get_entity(dest)
        keys = set()
        n = 0
        async for m in client.iter_messages(entity):  # newest first
            if m.date and m.date < since:
                break
            n += 1
            p, f = keys_of(m)
            if p:
                keys.add(p); keys.add(f)
        existing[dest] = keys
        print(f"dest {i}/{len(dest_ids)}: scanned {n} messages, {len(keys)//2} unique files", flush=True)

    grand = Counter()
    for i, span in enumerate(spans, 1):
        counts = Counter()
        seen_missing = set()
        messages = []
        for acct, cl in enumerate([client] + alt_clients, 1):
            try:
                src = await cl.get_entity(span["source"])
                # Mirror tgcf past: reverse from offset_id, stop at span end.
                # (min_id+max_id+reverse returned zero for some channels.)
                messages = []
                async for m in cl.iter_messages(
                        src, reverse=True, offset_id=span["from_offset"]):
                    if m.id > span["to_offset"]:
                        break
                    if m.id > span["from_offset"]:
                        messages.append(m)
            except Exception as e:
                print(f"span {i}/{len(spans)} account {acct}: {type(e).__name__}", flush=True)
                messages = []
            if messages:
                if acct > 1:
                    print(f"span {i}/{len(spans)}: readable via account {acct}", flush=True)
                break
        for m in messages:
            counts["scanned"] += 1
            ft = eligible(m, span["files"])
            if ft is None:
                counts["filtered_out"] += 1
                continue
            counts["eligible"] += 1
            p, f = keys_of(m)
            for dest in span["dest"]:
                if p in existing[dest] or f in existing[dest]:
                    counts["already_present"] += 1
                elif (dest, p) in seen_missing or (dest, f) in seen_missing:
                    counts["missing_duplicate_in_source"] += 1
                else:
                    counts["missing"] += 1
                    counts[f"missing_{ft}"] += 1
                    seen_missing.add((dest, p)); seen_missing.add((dest, f))
        grand.update(counts)
        print(f"span {i}/{len(spans)} ids {span['from_offset']}->{span['to_offset']}: "
              + " ".join(f"{k}={v}" for k, v in sorted(counts.items())), flush=True)

    print("TOTAL " + " ".join(f"{k}={v}" for k, v in sorted(grand.items())), flush=True)
    print("dry-run only; nothing was sent", flush=True)
    await client.disconnect()
    for c in alt_clients:
        await c.disconnect()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
