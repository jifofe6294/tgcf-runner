# tgcf-runner

Private state + scheduler for [`athulkrishna2015/tgcf`](https://github.com/athulkrishna2015/tgcf).

- `tgcf.config.json` — forwarding config and the `forwards[].offset` watermarks.
- `.github/workflows/run.yml` — hourly `tgcf past`.

The code itself is **not** here. The workflow checks out the public source repo
into `app/` and runs it; only the config comes from this repo. So source changes
in the public repo take effect on the next run with no sync step.

## Why this is split

`tgcf` records which messages it has already forwarded as an offset in its
config, and advances it after each run. That is the one piece of mutable state.

If the config lived in the public repo, the workflow would have to commit the
new offset back every hour, putting a commit on the public `main` branch forever.
Keeping it here means:

- the public repo's `main` stays clean,
- the forwarding config and all 23 source/dest channel IDs stay private,
- and this repo is the only thing that changes.

## Credentials

Stored as repository secrets here, never in the config file:

| Secret | |
|---|---|
| `API_ID` | Telegram API ID |
| `API_HASH` | Telegram API hash |
| `SESSION_STRING` | primary user session |
| `SESSION_STRING_2` | alternate account |
| `SESSION_STRING_3` | alternate account |

`SESSION_STRING_2` and `_3` are not optional. `tgcf` rotates across accounts when
it hits a flood wait; without them it degrades to a single account.

## Running it

Scheduled hourly at `:17` past the hour, or manually:

```bash
gh workflow run run.yml --repo athulkrishna2015/tgcf-runner
```

## Do not run local cron at the same time

Local cron and this workflow both advance the same offsets in
`tgcf.config.json` independently. Running both will double-post messages or
leave gaps. Pick one — this workflow is the intended one.