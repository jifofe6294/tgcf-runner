# tgcf-runner

Four-times-daily scheduler and forwarding state for
[`athulkrishna2015/tgcf`](https://github.com/athulkrishna2015/tgcf).

- `.github/workflows/run.yml` — the four-times-daily `tgcf past` run.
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
`github-actions[bot]` on `main` every day, forever, and publishes the forwarding
rules.

This runner repo is **public** so GitHub Actions minutes are free and
unlimited. That is a deliberate trade: `tgcf.config.json` and its history are
public too. The config lists the source and destination channels by name and ID,
and older commits may contain login metadata such as `phone_no`/`USERNAME`. The
workflow strips `login.phone_no` and `login.USERNAME` before every commit, and
`tgcf` does not use those fields for forwarding, but channel IDs/names remain by
necessity.

If exposing the channel list or old login metadata is unacceptable, keep the
state in a private companion repo and use this public repo only for the workflow,
or make this repo private and accept the private-repo minute quota.

| | |
|---|---|
| Public runner | free, unlimited Actions minutes |
| Private runner | draws on your plan's allowance — 2,000 min/month on GitHub Free |

This workflow runs **four times a day** at `17 1,7,13,21 * * *` UTC (01:17,
07:17, 13:17 and 21:17 UTC / 06:47, 12:47, 18:47 and 02:47 IST). The job
timeout is 6 hours (`360 minutes`), the GitHub-hosted maximum. The old
50-minute cap was removed because it cancelled runs during 3317-second and
3383-second (~55 minute) Telegram flood waits before the retry and the offset
commit. This repo is public, so Actions minutes are free and unlimited; a
self-hosted runner could raise the 6-hour limit if that ever matters.

You can always trigger it manually without waiting for the schedule:

```bash
gh workflow run run.yml --repo jifofe6294/tgcf-runner
```

## What is and isn't exposed

`tgcf.config.json` is committed here, so the current and historical file is
public. That includes every source and destination channel name and ID, and (in
older commits) login metadata such as `phone_no`/`USERNAME`. New commits strip
those two login fields, but the channel list cannot be removed without breaking
forwarding.

Credentials are **not** in the config. They are repository secrets:
`API_ID`, `API_HASH`, and the session strings. `write_config_to_file()` excludes
those keys from `login`, but it does not remove `phone_no`/`USERNAME`; the
workflow's commit step does.

If the channel list or old login metadata is sensitive, do not keep this repo
public. Use a private state repo (with a public workflow repo, if you want free
Actions minutes) or make this repo private.

### Logs

The workflow pipes `tgcf` output through `redact-log.pl` before GitHub writes
the log. It replaces account identities (`Primary account (Name (@user))`) and
the configured source/destination channel names with `[redacted]`, including
names split across wrapped log lines. Numeric channel IDs and other technical
output may remain.

GitHub does not allow editing existing logs in place. The previous run logs were
removed by deleting the workflow run history; new runs are redacted. The local
`tgcf.log` files were also removed because they contained message text, not
just account/channel names.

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

Scheduled four times a day (01:17, 07:17, 13:17 and 21:17 UTC / 06:47, 12:47, 18:47 and 02:47 IST), deliberately off `:00` where
GitHub's scheduler is oversubscribed and runs start late or get dropped. The
cron is written in UTC.

Manually:

```bash
gh workflow run run.yml --repo jifofe6294/tgcf-runner
gh run list --repo jifofe6294/tgcf-runner -L 5
gh run view <id> --repo jifofe6294/tgcf-runner --log-failed
```

Worst-case delivery lag is about 6 hours with four runs a day. If a run fails,
trigger the next one manually rather than waiting.

## Do not run local cron at the same time

Local cron and this workflow both advance the same offsets, independently.
Running both will double-post messages or leave gaps. Local cron is currently
**disabled** — all crontab entries are commented out, and the previous crontab
is backed up at `~/crontab.tgcf.bak`.

## Known issues

**Failed channels make the run red; skipped ones don't.** `tgcf past` exits
non-zero listing any channel that gave up mid-forward (`Channel incomplete`),
so a failed cycle shows up as a red build. Channels no account can access are
reported as skipped instead and stay green — that is a standing condition only
you can fix (re-join), not a forwarding failure.

A green run therefore still does **not** prove delivery (everything may have
been skipped or filtered). To confirm, check that the offsets actually moved:

```bash
gh api repos/jifofe6294/tgcf-runner/commits --jq '.[0].commit.message'
```

**Runs stop at 6 hours.** The job timeout is 360 minutes, the GitHub-hosted
maximum, so a hosted run is cancelled at 6h. Offsets are committed
periodically during the run (every 10 minutes) and again at exit by a commit
step that runs with `if: always()`, so progress is not lost even if the run
is hard-killed; the run itself stays red. A flood wait or hang longer than 6h will
not complete on hosted runners — the next scheduled run resumes from the
committed offsets. If that matters, use a self-hosted runner with a higher
timeout or split the work.

**Dropped connections during flood waits.** A 3383-second FloodWait once
killed a run: the wait used blocking `time.sleep()`, starving Telethon until
the server dropped the connection, and Telethon's `CancelledError` (a
`BaseException`) then escaped every `except Exception` handler. Fixed in
tgcf: waits use `asyncio.sleep`, `IncompleteReadError` counts as a dropped
connection, and spurious cancellations from Telethon disconnects are retried
like other connection errors instead of killing the run.

**10M destination-ID warning.** Telegram supports only about 10M messages
per channel. If a forwarded destination message ID exceeds 10,000,000,
`tgcf` logs a warning once per destination/run that the oldest messages in
that destination may be lost/no longer accessible — rotate to a new
destination channel before more history is lost. Only destinations are
checked: sources are not under our control. Current destination IDs are far
below this, so this is a guardrail for the future.

## Gotchas

**`import tgcf.config` silently creates an empty config.** If `tgcf.config.json`
is missing, `detect_config_type()` (`tgcf/config.py:196-203`) writes a default
`Config()` — with **zero forwards** — instead of raising. Any tool that imports
the module without a config present will quietly produce an empty one. This
happened once during setup: a dry-run import replaced a 23-forward config with an
empty stub. Check `len(config["forwards"])` if something looks mysteriously
inert.

## Layout

```
tgcf-runner/
├─ .github/workflows/run.yml   # four-times-daily tgcf past
├─ tgcf.config.json            # forwarding state + offsets (public; sensitive channel list)
├─ redact-log.pl               # masks account/channel names in run logs
└─ README.md
```

At run time the job assembles:

```
/home/runner/work/tgcf-runner/tgcf-runner/
├─ app/    # checked out from athulkrishna2015/tgcf
│  └─ tgcf.config.json   # copied in from cfg/
└─ cfg/    # this repo; offsets are committed back here
```