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
Putting it in the source repo would work, but it puts a commit from
`github-actions[bot]` on a public `main` every hour, forever, and publishes the
forwarding rules.

**Keep this repo private.** Its `tgcf.config.json` lists the source and
destination channels by name and ID. Those are personal and some are
adult-content channels — not something you want indexed or mirrored. The cost of
privacy is the private-repo minute quota:

| | |
|---|---|
| Public runner | free, unlimited |
| Private runner | draws on your plan's allowance — **2,000 min/month on GitHub Free** |

This workflow runs **twice a day** (`17 7,21 * * *` UTC — 02:47 and 12:47 IST).
Measured runs are 69–109s, so that's roughly **100–200 minutes/month**, about
5–10% of the allowance. Hourly would have cost ~1,150 minutes — 58%, which left
little headroom for a day with a backlog.

The lower frequency is deliberate. With no payment method on file, exceeding the
quota *blocks Actions entirely* rather than billing you — forwarding stops
silently and nothing notices until you find a gap in a destination channel. The
headroom is the safety margin. If you want to tighten delivery, raise the
frequency and add a payment method with a hard budget (overage is $0.006 per
Linux minute), rather than running close to the ceiling unpaid.

You can always trigger it manually without waiting for the schedule:

```bash
gh workflow run run.yml --repo jifofe6294/tgcf-runner
```

## What is and isn't exposed

`tgcf.config.json` is committed here, so **every source and destination channel
name and ID is in this repo's history.** That is why it is private — and why it
should never be made public. If it is ever publicised by accident, the channel
list has been disclosed and needs rotating, not just hiding.

Credentials are **not** in it. They are repository secrets, and
`write_config_to_file()` in `tgcf/config.py` strips the `login` block when it
writes the config, so the committed file contains no `API_ID`, `API_HASH`, or
session string.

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

Scheduled twice a day, deliberately off `:00` where GitHub's scheduler is
oversubscribed and runs start late or get dropped. The cron is written in UTC
but chosen for IST (UTC+5:30):

| UTC | IST | |
|---|---|---|
| `21:17` | **02:47** | while asleep — clears the overnight backlog |
| `07:17` | **12:47** | awake, midday — clears the morning batch |

Manually:

```bash
gh workflow run run.yml --repo jifofe6294/tgcf-runner
gh run list --repo jifofe6294/tgcf-runner -L 5
gh run view <id> --repo jifofe6294/tgcf-runner --log-failed
```

Worst-case delivery lag is ~12 hours. If a run fails, trigger the next one
manually rather than waiting.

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