"""Cross-channel duplicate cleanup: same file in multiple destinations.

Phase 1 (CROSS_MODE=collect, CROSS_DESTS=1,5): scan those destinations,
record messages whose identity hashes appear in more than one
destination's index file, write cross-candidates-<dest>.json (message
id, date, hashes only). Split per destination so forwarding is never
blocked for hours; the workflow commits candidate files.

Phase 2 (CROSS_MODE=delete, CROSS_DESTS=1,5): read ALL candidate files,
group by shared identity hash (union-find), keep the earliest-dated
copy overall, delete the rest in the selected destinations.
Counts only in log.
"""
import asyncio
import glob
import json
import os
import sys
from collections import defaultdict

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession

from dedupe_channels import media_key, key_hashes


def load_overlap():
    seen = defaultdict(set)
    for fn in glob.glob("dedupe-index-*.log"):
        dest = fn[len("dedupe-index-"):-len(".log")]
        for line in open(fn, encoding="utf-8"):
            h = line.strip()
            if h:
                seen[h].add(dest)
    return {h for h, ds in seen.items() if len(ds) > 1}


def plan(candidates):
    """candidates: list of dicts dest/id/date/hashes. Returns delete set
    of (dest, id) keeping earliest date per identity group."""
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i, c in enumerate(candidates):
        for h in c["hashes"]:
            union(("msg", i), ("hash", h))
    groups = defaultdict(list)
    for i, c in enumerate(candidates):
        groups[find(("msg", i))].append(c)
    delete = set()
    multi = 0
    for members in groups.values():
        if len({m["dest"] for m in members}) < 2:
            continue
        multi += 1
        members.sort(key=lambda m: (m["date"], m["dest"], m["id"]))
        for m in members[1:]:
            delete.add((m["dest"], m["id"]))
    return delete, multi


async def main():
    mode = os.environ.get("CROSS_MODE", "collect")
    cfg = json.load(open("tgcf.config.json"))
    all_dests = sorted({d for f in cfg.get("forwards", []) for d in (f.get("dest") or [])})
    only = os.environ.get("CROSS_DESTS", "").strip()
    dests = [(int(x), all_dests[int(x) - 1]) for x in only.split(",") if x.strip()] \
        if only else list(enumerate(all_dests, 1))
    client = TelegramClient(StringSession(os.environ["SESSION_STRING"]),
                            int(os.environ["API_ID"]), os.environ["API_HASH"])
    await client.start()
    if mode == "collect":
        overlap = load_overlap()
        print(f"overlap hashes: {len(overlap)}", flush=True)
        for i, dest in dests:
            entity = await client.get_entity(dest)
            found = []
            scanned = 0
            async for m in client.iter_messages(entity):
                scanned += 1
                if m.media is not None:
                    key = media_key(m)
                    if key is not None:
                        hashes = [h for h in key_hashes(key) if h in overlap]
                        if hashes:
                            found.append({"dest": dest, "id": m.id,
                                          "date": m.date.isoformat(),
                                          "hashes": list(key_hashes(key))})
                if scanned % 20000 == 0:
                    print(f"dest {i}: scanned {scanned} candidates {len(found)}", flush=True)
            fn = f"cross-candidates-{dest}.json"
            with open(fn, "w", encoding="utf-8") as f:
                json.dump(found, f)
            print(f"dest {i}: scanned={scanned} candidates={len(found)} -> {fn}", flush=True)
    elif mode == "delete":
        candidates = []
        for fn in sorted(glob.glob("cross-candidates-*.json")):
            candidates += json.load(open(fn, encoding="utf-8"))
        delete, multi = plan(candidates)
        print(f"candidates={len(candidates)} cross-channel groups={multi} "
              f"to_delete={len(delete)}", flush=True)
        for i, dest in dests:
            ids = sorted(mid for d, mid in delete if d == dest)
            print(f"dest {i}: deleting {len(ids)}", flush=True)
            if not ids:
                continue
            entity = await client.get_entity(dest)
            for j in range(0, len(ids), 100):
                batch = ids[j:j + 100]
                while True:
                    try:
                        await client.delete_messages(entity, batch)
                        break
                    except FloodWaitError as e:
                        print(f"  flood wait {e.seconds}s", flush=True)
                        await asyncio.sleep(e.seconds + 5)
            print(f"dest {i}: deleted {len(ids)}", flush=True)
    else:
        print(f"unknown CROSS_MODE {mode}")
        return 2
    await client.disconnect()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
