# tgcf-runner

Private scheduler and forwarding state for
[`athulkrishna2015/tgcf`](https://github.com/athulkrishna2015/tgcf).

This repo holds the only two things the scheduled job needs that are not code:

- `tgcf.config.json` — forwarding config and the `forwards[].offset` watermarks.
- `.github/workflows/run.yml` — the hourly `tgcf past` run.

**The code is not here.** The workflow checks out the public source repo into
`app/` and runs it; only the config comes from this repo. Source changes in the
public repo take effect on the next run, with no sync step.

## Status

Working. Last verified end-to-end by run `38764883767` — green in 1m29s, all 23
source channels reachable, all three accounts connected.

## Why this repo exists

`tgcf` remembers which messages it has already forwarded as an integer offset in
its config, and advances it after every run. That is the one piece of mutable
state, and it is what forces a design decision.

The previous setup kept the config in the public repo as a `TGCF_CONFIG_JSON`
secret. That could never have worked:

```bash
echo '${{ secrets.TGCF_CONFIG_JSON }}' > tgcf.config.json   # every run
```

The workflow rewrote the config from the static secret at the start of each run,
discarding the offsets the previous run had just advanced. Every run restarted
from the same point and re-posted everything since it.

The obvious fixes all cost something:

| Option | Problem |
|---|---|
| Commit offsets to the public repo | a commit on public `main` every hour, forever; channel IDs exposed |
| Commit to a side branch in the public repo | still public, still noisy |
| MongoDB (`MONGO_CON_STR`) | works, but needs an external cluster and seeding — `setup_mongo()` writes an *empty* default config on first connect |
| Repository variables + PAT | works, but mints a repo-scoped PAT |

So the config lives here instead. The public repo's `main` stays clean, the
forwarding config and all 23 source/dest channel IDs stay private, and this repo
is the only thing that changes.

Because the workflow pushes to *this* repo, it needs `contents: write` — which
`GITHUB_TOKEN` supplies automatically. No PAT exists anywhere.

## Credentials

Stored as repository secrets here, never in the config file:

| Secret | |
|---|---|
| `API_ID` | Telegram API ID |
| `API_HASH` | Telegram API hash |
| `SESSION_STRING` | primary user session |
| `SESSION_STRING_2` | alternate account |
| `SESSION_STRING_3` | alternate account |

`SESSION_STRING_2` and `_3` are **not optional**. `tgcf` rotates across accounts
when it hits a flood wait; the earlier workflow passed only the primary session,
which silently reduced it to a single account.

The config file itself is safe to commit: `write_config_to_file()` in
`tgcf/config.py` strips the `login` block, so it never contains `API_ID`,
`API_HASH`, or any session string.

## Running it

Scheduled hourly at **`:17`** past the hour — deliberately off `:00`, where
GitHub's scheduler is oversubscribed and runs start late or get dropped.

Manually:

```bash
gh workflow run run.yml --repo athulkrishna2015/tgcf-runner
```

Check on it:

```bash
gh run list --repo athulkrishna2015/tgcf-runner -L 5
gh run view <id> --repo athulkrishna2015/tgcf-runner --log-failed
```

## Do not run local cron at the same time

Local cron and this workflow both advance the same offsets, independently.
Running both will double-post messages or leave gaps. Local cron is currently
**disabled** — all three crontab entries are commented out, and the previous
crontab is backed up at `~/crontab.tgcf.bak`.

Re-enabling local cron means disabling this workflow first.

## Known issues

**A flood-failed run still exits 0.** `tgcf` catches forwarding errors internally
and rotates accounts, so the process returns success even if nothing was
forwarded. The first verified run hit `WorkerBusyTooLongRetryError` on every
forward, reported "No new messages; offsets unchanged", and still went green.

This means a green run does not prove messages were delivered. To confirm, check
that the offsets actually moved:

```bash
gh run list --repo athulkrishna2015/tgcf-runner -L 1
gh api repos/athulkrishna2015/tgcf-runner/commits --jq '.[0].commit.message'
```

Fixing this properly means making `tgcf past` exit non-zero when it forwards
nothing despite pending messages, so a failed cycle is visible as a red build.

## Gotchas

**`import tgcf.config` silently creates an empty config.** If `tgcf.config.json`
is missing, `detect_config_type()` (`tgcf/config.py:196-203`) writes a default
`Config()` — with **zero forwards** — instead of raising. Any tool that imports
the module without a config present will quietly produce an empty one. This
happened once during setup: a dry-run import replaced a 23-forward config with an
empty stub. Check `len(config["forwards"])` if something looks mysteriously inert.

**`ubuntu-latest` moves to Ubuntu 26 on 2026-10-19.** Nothing to do, but a step
behaving differently after that date is expected.

## Layout

```
tgcf-runner/
├─ .github/workflows/run.yml   # hourly tgcf past
├─ tgcf.config.json            # private forwarding state + offsets
└─ README.md
```

At run time the job assembles:

```
/home/runner/work/tgcf-runner/
├─ app/    # checked out from athulkrishna2015/tgcf
│  └─ tgcf.config.json   # copied in from cfg/
└─ cfg/    # this repo; offsets are committed back here
```