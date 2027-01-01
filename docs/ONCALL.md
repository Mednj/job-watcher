# On-call paging and Claude diagnosis

Job Watcher pages the administrator's phone through [ntfy](https://ntfy.sh), a free push
notification app, when scanning stops. Pages never go to users' Telegram chats.

## When it pages

| Problem | Condition |
| --- | --- |
| Scanner stopped | A source worker died, or no board at all was checked for 10 min |
| LinkedIn, JobTeaser or HelloWork down | No successful check for 10 min although checks were tried (all failed or were refused), or the health monitor reports the source stalled. LinkedIn, which runs one feed round every 30 min, pages after two missed rounds (60 min) |

- A new problem pages at once with urgent priority (loud, even in Do Not Disturb if you allow ntfy to override it).
- Each problem pages at most once an hour (`PAGE_REPEAT_MINUTES`, 60), even if it recovers and fails again in between: a repeat failure within the hour is only recorded under Events.
- While anything is still down, one combined "Still down" reminder an hour.
- Claude's analysis follows the first page actually sent for an incident.
- Recovery sends a quiet "Back to normal" message, only for a problem that rang the phone.
- Each step is also listed under Events on the Monitoring page.
- The first 10 min after a restart or deploy never page.

## Self-healing (known, safe fixes only)

- Dead or stalled source worker: the worker is restarted.
- JobTeaser pages time out or fail (stuck Chromium): the dedicated browser is closed through
  CDP, Docker restarts its container with the same profile, and failing JobTeaser searches
  are retried within a minute. Security challenges are never touched; solve them by hand.
- HTTP 429 cooldowns and blocks are never bypassed.

## Claude diagnosis

When a page opens, the app builds a small bundle (the source's last 50 checks, its distinct
errors in 24 h, pacing, other sources in the last hour, recent events; at most 16,000
characters, times in local time) and sends it once to Claude Haiku with a fixed runbook.
The answer arrives as a second ntfy message, written like an on-call teammate, and is
saved in Events:

> 🤖 Claude (on-call agent): LinkedIn alert
> Hi, I looked into the LinkedIn alert.
> What happened: ... / My read: ... / What I'd do: ...

Set `ONCALL_NAME` to be greeted by name (otherwise the first administrator's user name
is used, unless it is "admin"). An empty answer is asked again once; every call logs its
stop reason and token usage (never the text).

- One call per incident, at most 20 a day (`DIAGNOSIS_DAILY_CAP`), no prompt caching, no tools.
- Admins can turn it off on Monitoring > Phone paging ("Claude analysis of incidents"). The choice is kept in the database, survives restarts and releases, and is logged under Events. Off means no request is sent to the Claude API, so no tokens are used; paging is unchanged.
- `CLAUDE_DIAGNOSIS=off` on the server switches it off too (the page switch is then greyed out).
- The key comes from the `ANTHROPIC_API_KEY` GitHub Actions secret, passed only to the
  production deploy step and from there to the app container. It can also be set in
  `/etc/job-watcher.env`. The app only checks that it is set.
- Without a key or credit, paging works the same, without a diagnosis.

## Setup

1. Install ntfy on your phone (Android: Play Store or F-Droid; iPhone: App Store).
2. Open the Monitoring page and copy the topic under "Phone paging". Subscribe to it in
   the app (server `https://ntfy.sh`). Keep the name private.
3. Press "Send test page".
4. Android: in ntfy, allow it to override Do Not Disturb, and give urgent messages a loud
   sound.

## Settings

`PAGING`, `NTFY_URL`, `NTFY_TOPIC`, `PAGE_AFTER_MINUTES` (10), `PAGE_REPEAT_MINUTES` (60),
`SELF_HEAL`, `HEARTBEAT_URL`, `CLAUDE_DIAGNOSIS`, `DIAGNOSIS_MODEL` (claude-haiku-5-5),
`DIAGNOSIS_DAILY_CAP` (20), `ONCALL_NAME`. See `.env.example`.

The app cannot page when the whole server or app is down. For that, set `HEARTBEAT_URL`
to an outside dead man's switch (for example a free healthchecks.io check that notifies
ntfy). The app pings it every minute while nothing is paging.
