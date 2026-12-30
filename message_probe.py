#!/usr/bin/env python3
"""Compare specific messages in a channel: are they duplicates?

Read-only. Env: API_ID, API_HASH, SESSION_STRING,
CHANNEL_ID (bare id from a t.me/c/<id>/<msg> link, or full -100... id),
MESSAGE_IDS (comma-separated).
Logs identity fields with names/captions hashed, so no file names or
caption text appear in the public Actions log.
"""
import asyncio
import hashlib
import os
import sys

from telethon import TelegramClient
from telethon.sessions import StringSession

from dedupe_channels import media_key


def h(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:12]


async def main():
    channel = int(os.environ["CHANNEL_ID"])
    if channel > 0:
        channel = int(f"-100{channel}")
    ids = [int(x) for x in os.environ["MESSAGE_IDS"].split(",") if x.strip()]
    client = TelegramClient(StringSession(os.environ["SESSION_STRING"]),
                            int(os.environ["API_ID"]), os.environ["API_HASH"])
    await client.start()
    await client.get_dialogs()
    entity = await client.get_entity(channel)
    messages = await client.get_messages(entity, ids=ids)
    keys = {}
    for mid, m in zip(ids, messages):
        if m is None:
            print(f"msg {mid}: not found", flush=True)
            continue
        key = media_key(m)
        keys[mid] = key
        if key is None:
            print(f"msg {mid}: date={m.date} text-only len={len(m.text or '')} "
                  f"text_hash={h(m.text or '')}", flush=True)
        elif key[0] == "doc":
            _, doc_id, mime, size, name, extra, cap = key
            print(f"msg {mid}: date={m.date} doc mime={mime} size={size} "
                  f"name_hash={h(name)} extra={extra} caption_hash={cap} "
                  f"caption_len={len(m.text or '')} doc_id_hash={h(doc_id)} "
                  f"grouped={m.grouped_id}", flush=True)
        elif key[0] == "photo":
            _, photo_id, sizes, cap = key
            print(f"msg {mid}: date={m.date} photo sizes={sizes} "
                  f"caption_hash={cap} caption_len={len(m.text or '')} "
                  f"photo_id_hash={h(photo_id)} grouped={m.grouped_id}", flush=True)
        else:
            print(f"msg {mid}: date={m.date} other={key[1]}", flush=True)
    found = [i for i in ids if keys.get(i)]
    for a in range(len(found)):
        for b in range(a + 1, len(found)):
            ka, kb = keys[found[a]], keys[found[b]]
            primary = ka[:2] == kb[:2]
            fallback = (ka[0],) + ka[2:] == (kb[0],) + kb[2:]
            print(f"pair {found[a]} vs {found[b]}: same_media_id={primary} "
                  f"same_fallback_identity={fallback} "
                  f"duplicate_by_dedupe_rules={primary or fallback}", flush=True)
    await client.disconnect()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
