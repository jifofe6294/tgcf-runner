#!/usr/bin/env python3
"""Missing-only backfill SEND. Approved by repo owner 2026-12-30.

Recomputes the missing set exactly like backfill_dryrun.py (same spans,
same file filter, same media identity against destination contents since
2026-11-20), then forwards only the missing files, in source order,
drop_author=True (tgcf show_forwarded_from=false), in batches of 25 with
tgcf's 5s past delay, rotating accounts on flood waits.

Resume-safe: a rerun recomputes missing from the destination, so files
already delivered are excluded. After an ambiguous send error the batch
is re-checked against the destination's newest messages before retrying,
so a partially delivered batch is not duplicated.

Counts only in logs: no channel names, file names or captions.
Aborts if the missing count exceeds MAX_SEND (default 11072) so a logic
drift cannot turn into a mass send.
"""
import asyncio
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timezone

from telethon import TelegramClient
from telethon.errors import ChatForwardsRestrictedError, FloodWaitError
from telethon.sessions import StringSession

from backfill_dryrun import eligible, keys_of

BATCH = 25
DELAY = 5  # tgcf past.delay
MAX_SEND = int(os.environ.get("MAX_SEND", "11072"))


async def main():
    spans = json.load(open("backfill_spans.json"))["spans"]
    since = datetime.fromisoformat(
        os.environ.get("DEDUPE_SINCE", "2026-11-20")).replace(tzinfo=timezone.utc)
    dest_ids = sorted({d for s in spans for d in s["dest"]})
    print(f"spans: {len(spans)}  destinations: {len(dest_ids)}  mode: SEND missing-only",
          flush=True)

    clients = []
    for var in ("SESSION_STRING", "SESSION_STRING_2", "SESSION_STRING_3"):
        if os.environ.get(var):
            c = TelegramClient(StringSession(os.environ[var]),
                               int(os.environ["API_ID"]), os.environ["API_HASH"])
            await c.start()
            clients.append(c)
    for acct, cl in enumerate(clients, 1):
        dialogs = await cl.get_dialogs()
        print(f"account {acct}: {len(dialogs)} dialogs", flush=True)
    client = clients[0]

    # Existing media identity per destination (same bound as dry-run).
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
                keys.add(p)
                keys.add(f)
        existing[dest] = keys
        print(f"dest {i}/{len(dest_ids)}: scanned {n} messages, "
              f"{len(keys)//2} unique files", flush=True)

    # Missing work list: (span_index, source_id, dest_id, [message ids],
    # {message_id: (primary_key, fallback_key)})
    work = []
    grand = Counter()
    for i, span in enumerate(spans, 1):
        counts = Counter()
        seen_missing = set()
        messages = []
        for acct, cl in enumerate(clients, 1):
            try:
                src = await cl.get_entity(span["source"])
                messages = []
                async for m in cl.iter_messages(
                        src, reverse=True, offset_id=span["from_offset"]):
                    if m.id > span["to_offset"]:
                        break
                    if m.id > span["from_offset"]:
                        messages.append(m)
            except Exception as e:
                print(f"span {i}/{len(spans)} account {acct}: {type(e).__name__}",
                      flush=True)
                messages = []
            if messages:
                break
        per_dest = {d: ([], {}) for d in span["dest"]}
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
                    seen_missing.add((dest, p))
                    seen_missing.add((dest, f))
                    ids, keymap = per_dest[dest]
                    ids.append(m.id)
                    keymap[m.id] = (p, f)
        for dest, (ids, keymap) in per_dest.items():
            if ids:
                work.append((i, span["source"], dest, ids, keymap))
        grand.update(counts)
        print(f"span {i}/{len(spans)}: "
              + " ".join(f"{k}={v}" for k, v in sorted(counts.items())), flush=True)

    total_missing = grand["missing"]
    print("TOTAL " + " ".join(f"{k}={v}" for k, v in sorted(grand.items())), flush=True)
    if total_missing > MAX_SEND:
        print(f"ABORT: missing {total_missing} exceeds MAX_SEND {MAX_SEND}", flush=True)
        return 2
    if total_missing == 0:
        print("nothing missing; done", flush=True)
        return 0

    flood_until = [0.0] * len(clients)
    sent_total = 0
    started = time.time()

    async def dest_recent_keys(dest, limit=300):
        entity = await client.get_entity(dest)
        keys = set()
        async for m in client.iter_messages(entity, limit=limit):
            p, f = keys_of(m)
            if p:
                keys.add(p)
                keys.add(f)
        return keys

    for span_i, source_id, dest, ids, keymap in work:
        # Accounts that can resolve both source and destination.
        allowed = []
        for acct, cl in enumerate(clients):
            try:
                await cl.get_entity(source_id)
                await cl.get_entity(dest)
                allowed.append(acct)
            except Exception:
                pass
        print(f"span {span_i}: sending {len(ids)} files, accounts "
              f"{[a + 1 for a in allowed]}", flush=True)
        if not allowed:
            print(f"span {span_i}: no account can send; skipping", flush=True)
            continue

        pending = list(ids)
        while pending:
            batch = pending[:BATCH]
            # Pick an account not flood-parked; wait if all are.
            while True:
                now = time.time()
                ready = [a for a in allowed if now >= flood_until[a]]
                if ready:
                    acct = ready[0]
                    break
                wait = min(flood_until[a] for a in allowed) - now
                print(f"all accounts flood-parked; waiting {int(wait)}s "
                      f"(sent {sent_total}/{total_missing})", flush=True)
                await asyncio.sleep(min(wait, 60))
            cl = clients[acct]
            try:
                src_entity = await cl.get_entity(source_id)
                await cl.forward_messages(dest, batch, src_entity,
                                          drop_author=True)
            except FloodWaitError as e:
                flood_until[acct] = time.time() + e.seconds + 5
                print(f"account {acct + 1} flood wait {e.seconds}s; rotating",
                      flush=True)
                continue
            except ChatForwardsRestrictedError:
                print(f"span {span_i}: forwards restricted; skipping "
                      f"{len(pending)} files", flush=True)
                pending = []
                break
            except Exception as e:
                # Ambiguous: batch may have partly landed. Re-check the
                # destination before retrying to avoid duplicates.
                print(f"send error {type(e).__name__}; verifying batch in dest",
                      flush=True)
                await asyncio.sleep(10)
                recent = await dest_recent_keys(dest)
                landed = [mid for mid in batch
                          if keymap[mid][0] in recent or keymap[mid][1] in recent]
                if landed:
                    print(f"batch partially landed: {len(landed)}/{len(batch)}",
                          flush=True)
                    sent_total += len(landed)
                    pending = [m for m in pending if m not in set(landed)]
                else:
                    flood_until[acct] = time.time() + 60
                continue
            sent_total += len(batch)
            pending = pending[len(batch):]
            if sent_total % 250 < BATCH or not pending:
                elapsed = int(time.time() - started)
                print(f"progress: sent {sent_total}/{total_missing} "
                      f"elapsed {elapsed}s", flush=True)
            if pending:
                await asyncio.sleep(DELAY)

    print(f"DONE sent={sent_total} missing_was={total_missing} "
          f"elapsed={int(time.time() - started)}s", flush=True)
    for c in clients:
        await c.disconnect()
    return 0 if sent_total == total_missing else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
