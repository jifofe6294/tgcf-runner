# tgcf-runner

Hourly scheduler and forwarding state for
[`athulkrishna2015/tgcf`](https://github.com/athulkrishna2015/tgcf).

- `.github/workflows/run.yml` — the hourly `tgcf past` run.
- `tgcf.config.json` — forwarding config and the `forwards[].offset` watermarks.

**The code is not here.** The workflow checks out the public source repo into
`app/` and runs it; only the config comes from this repo. Source changes in the
source repo take effect on the next run, with no sync step.

## Why this repo is separate

`tgcf` remembers which messages it has already forwarded as an integer offset in
its config, and advances it after every run. That is the one piece of mutable
state, and it is what forces a design decision.

The original setup kept the config in the source repo as a `TGCF_CONFIG_JSON`
secret. That could never have worked:

```bash
echo '${{ secrets.TGCF_CONFIG_JSON }}' > tgcf.config.json   # every run
```

The workflow rewrote the config from the static secret at the start of each run,
discarding the offsets the previous run had just advanced. Every run restarted
from the same point and re-posted everything since.

So the config has to live somewhere the workflow can actually commit back to.
Two things fell out of putting it here rather than in the source repo:

- **The source repo's `main` stays clean.** Otherwise it takes one commit per
  hour, forever, from `github-actions[bot]`.
- **Actions minutes are free and unlimited.** GitHub-hosted runners are free on
  public repositories. On a private repo this workload burns roughly 1,030
  minutes/month — just over half of the 2,000/month that GitHub Free includes —
  and if you have no payment method on file, exceeding the quota **blocks**
  usage rather than charging you. That would silently stop forwarding, with
  nothing scheduled to notice. Making this repo public removes the ceiling
  entirely, which is the whole point of the split.

The earlier version of this repo was private, which kept the channel IDs
confidential at the cost of that quota. This is the deliberate trade.

## What is public here

`tgcf.config.json` is committed, so **the 23 source and destination channel IDs
and the forwarding offsets are public.** That is accepted, not overlooked.

Credentials are **not**. They are repository secrets, which GitHub never exposes
in a public repo, and `write_config_to_file()` in `tgcf/config.py` strips the
`login` block when it writes the config, so the committed file contains no
`API_ID`, `API_HASH`, or session string.

## Credentials

Stored as repository secrets:

| Secret | |
|---|---|
| `API_ID` | Telegram API ID |
| `API_HASH` | Telegram API hash |
| `SESSION_STRING` | primary user session |
| `SESSION_STRING_2` | alternate account |
| `SESSION_STRING_3` | alternate account |

`SESSION_STRING_2` and `_3` are **not optional**. `tgcf` rotates across accounts
when it hits a flood wait; the earliest version of this workflow passed only the
primary session, which silently reduced it to a single account.

## Running it

Scheduled hourly at **`:17`** past the hour — deliberately off `:00`, where
GitHub's scheduler is oversubscribed and runs start late or get dropped.

```bash
gh workflow run run.yml --repo jifofe6294/tgcf-runner
gh run list --repo jifofe6294/tgcf-runner -L 5
gh run view <id> --repo jifofe6294/tgcf-runner --log-failed
```

## Do not run local cron at the same time

Local cron and this workflow both advance the same offsets, independently.
Running both will double-post messages or leave gaps. Local cron is currently
**disabled** — all three crontab entries are commented out, and the previous
crontab is backed up at `~/crontab.tgcf.bak`.

## Known issues

**A flood-failed run still exits 0.** `tgcf` catches forwarding errors internally
and rotates accounts, so the process returns success even if nothing was
forwarded. A verified run hit `WorkerBusyTooLongRetryError` on every forward,
reported "No new messages; offsets unchanged", and still went green.

A green run therefore does **not** prove delivery. To confirm, check that the
offsets actually moved:

```bash
gh api repos/jifofe6294/tgcf-runner/commits --jq '.[0].commit.message'
```

Fixing this properly means making `tgcf past` exit non-zero when it forwards
nothing despite pending messages, so a failed cycle shows up as a red build.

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
├─ tgcf.config.json            # forwarding state + offsets (public)
└─ README.md
```

At run time the job assembles:

```
/home/runner/work/tgcf-runner/
├─ app/    # checked out from athulkrishna2015/tgcf
│  └─ tgcf.config.json   # copied in from cfg/
└─ cfg/    # this repo; offsets are committed back here
```