# Job Watcher

Job Watcher monitors selected job-search sources for opportunities in France and
sends matching alerts to each user's Telegram bot. It includes a web dashboard,
private accounts and searches, a persistent alert queue, and per-source health
reporting. It is a personal monitoring tool; it cannot guarantee that it sees a
job before another candidate or captures every listing on a site.

<p>
  <a href="https://job-watcher.yndevs.com/"><img src="https://img.shields.io/badge/Live_app-job--watcher.yndevs.com-16a34a?style=for-the-badge" alt="Live app"/></a>
</p>

**Live app:** [job-watcher.yndevs.com](https://job-watcher.yndevs.com/) (create an account from the sign-in screen).

## Job Watcher in 59 seconds

[![The explainer video: a new offer appears and reaches the phone two seconds later](docs/images/explainer-preview.webp)](https://github.com/Mednj/job-watcher/blob/main/app/static/video/explainer.mp4)

<sub>Click to watch the whole video, with sound. The offers are invented and the times are typical ones.</sub>

![Job Watcher dashboard: opportunity radar in dark mode](docs/images/dashboard.webp)

<table>
  <tr>
    <td width="50%"><img src="docs/images/dashboard-light.webp" alt="Opportunity radar in light mode"/></td>
    <td width="50%"><img src="docs/images/source-performance.webp" alt="Source performance page"/></td>
  </tr>
  <tr>
    <td align="center"><sub>Light mode</sub></td>
    <td align="center"><sub>Source performance per job board</sub></td>
  </tr>
</table>

<table>
  <tr>
    <td width="33%"><img src="docs/images/mobile.webp" alt="Dashboard on a phone"/></td>
    <td width="33%"><img src="docs/images/telegram.webp" alt="Telegram alerts with publication time, match and quick actions"/></td>
    <td width="33%"><img src="docs/images/telegram-actions.webp" alt="Telegram alert marked as applied"/></td>
  </tr>
  <tr>
    <td align="center"><sub>Mobile dashboard</sub></td>
    <td align="center"><sub>Telegram alerts</sub></td>
    <td align="center"><sub>Applied, Not relevant and Block company buttons</sub></td>
  </tr>
</table>

<sub>Dashboard screenshots use demo data.</sub>

## Current capabilities

- **Separate accounts:** users register and sign in. Searches, job history,
  Telegram settings, application tracking, and blocked-company lists are private
  to each account. Administrators can disable accounts.
- **Automation key:** each user can create one revocable key for a tool such as
  n8n. It only lists that account's applications (without personal notes) and
  changes their status; every other route refuses it.
- **Statuses from your mailbox:** an [n8n workflow](https://github.com/Mednj/n8n-gmail-job-watcher)
  uses that key to read recruiters' replies in Gmail and mark clear rejections; interviews and
  doubtful cases are sent to you on Telegram ([how](#application-replies-n8n)).
- **Flexible searches:** configure keywords, French location, contract and
  experience preferences, selected sources, and terms to exclude.
- **Telegram alerts:** each user configures their own bot token and chat ID.
  New matches are queued durably and sent without waiting for the next scheduled
  scan. Pending alerts wait until Telegram is configured.
- **Dashboard:** review jobs and source health, track applications, block
  companies, retry failed Telegram deliveries, and see alert timing. The headline
  timing is the median from discovery to delivery; the all-time 95th percentile
  and count of alerts taking over five minutes expose slow outliers.
- **Light and dark modes:** switch the dashboard palette from the top bar; the
  choice is saved in that browser without exposing it to other accounts.
- **Persistent storage:** searches, source state, job history, user settings, and
  pending deliveries survive container restarts in the data volume.
- **Failure detection:** source checks are logged (Monitoring > Check history).
  Configured monitoring thresholds trigger administrator notifications through ntfy;
  when AI diagnosis is enabled, Claude can propose a cause and next steps
  ([on-call](docs/ONCALL.md)).
- **Application progress:** explicitly opt in after confirming you applied, then
  manage statuses, dates, notes, and change history in **My applications**. Existing
  applied offers are not added automatically.

## End-to-end architecture

[![Job Watcher end to end: job boards, scanner, matching, alerts, check history, health monitor, on-call pager, Claude diagnosis agent, n8n workflow for application replies, MCP and the release path](docs/images/end-to-end-architecture.webp)](docs/images/end-to-end-architecture.png)

<sub>Made in Lucidchart, animated afterwards. Click for the still picture.</sub>

The platform combines source monitoring, matching and queued alerts with operational
checks. Coverage and delivery timing depend on upstream services and the deployment.
One pass through the system, left to right:

1. **Find.** The **scanner** runs one worker per job board. LinkedIn searches from every
   account that share a location, contract and experience level are fetched with **one
   shared, paced query** (`((java) OR (data) OR ...)`). Refresh intervals depend on each
   source's configured schedule, cooldowns and rate limits. JobTeaser runs in its own Chromium,
   driven over CDP. Every board has adaptive pacing: an HTTP 429 slows that board down, it
   is never bypassed.
2. **Match.** New listings go through title matching with synonyms (DevOps also finds SRE,
   Java also finds Spring) in strong, possible and near tiers, then cross-board dedupe so
   the same offer seen on two boards alerts once.
3. **Alert.** Matches enter a **durable queue** and go out at once to each user's own
   Telegram bot. Job Watcher only sends offers there, never service health.
4. **Watch.** Every check of every board is written to the **check history** (result,
   duration, error; 7 days in detail, 180 days hourly), visible under Monitoring > Check
   history.
5. **Page.** The **health monitor** reads that history. If the scanner stops or a main
   source exceeds its configured failure threshold, the **on-call pager** notifies the
   administrator through [ntfy](https://ntfy.sh) and reports recovery. Configured recovery
   actions include restarting a dead worker or recycling a stuck JobTeaser Chromium.
   Thresholds and repeat intervals are described in [docs/ONCALL.md](docs/ONCALL.md).
6. **Diagnose.** When an incident opens, the **Claude diagnosis agent** sends one compact
   bundle (the board's last 50 checks, its distinct errors, pacing and recent events) to
   Claude Haiku with a fixed runbook. When enabled, a follow-up notification includes a
   proposed cause, confidence, evidence and suggested action. It is an AI-assisted
   assessment, not a confirmed diagnosis. One call per incident, at most 20 a day.
   Details: [docs/ONCALL.md](docs/ONCALL.md).
7. **Ask.** Users open the dashboard in a browser, and Claude (desktop, web or phone) can
   query the same data through the read-only **MCP endpoint** `/mcp`, signed in with
   OAuth 2.1. See [AI agents (MCP)](#ai-agents-mcp).
8. **Follow up.** The **n8n workflow** on the same server picks up each new reply in Gmail, asks
   Claude Haiku for the outcome, company and job title, and matches them to a tracked
   application. One clear rejection updates the status through the REST API; anything else
   is a Telegram message. See [Application replies (n8n)](#application-replies-n8n).
9. **Ship.** A pull request into `dev` is tested on GitHub's runners; the merge is checked
   once more, promoted to `test`, `pre-prod` and `main` in one push, and deployed by a
   self-hosted runner on the server (database backup, rollback images, health check),
   after the required checks pass. Deployment time varies with the checks, image builds
   and server health. See [docs/CI_CD.md](docs/CI_CD.md).

## Deployment

[![Architecture: devices, Anthropic cloud, Cloudflare and the home server](docs/images/architecture.webp)](docs/images/architecture.png)

<sub>Made in Lucidchart, animated afterwards. Click for the still picture.</sub>

Job Watcher runs on a **home server** (Ubuntu VM) with Docker Compose: the FastAPI
app (dashboard, REST API, scanner, remote MCP endpoint) and a dedicated Chromium
for JobTeaser. Cloudflare publishes it at
[job-watcher.yndevs.com](https://job-watcher.yndevs.com/) with TLS; nothing runs in a
public cloud.

- **Data:** SQLite on the host (`jobs.sqlite3`; OAuth tokens for the MCP endpoint in
  `mcp-auth.sqlite3`), backed up and integrity-checked before every deployment.
- **CI/CD:** GitHub Actions. Hosted runners lint and test (pytest in parallel, Playwright
  UI tests); a **self-hosted runner on the server** builds and boots the real image in
  isolation and runs the production deploy after the required checks pass. Duration
  depends on the checks, image builds and server health.
  Diagrams, tools and safety nets: [docs/CI_CD.md](docs/CI_CD.md).
- **Promotion:** feature branch → `dev` → `test` → `pre-prod` → `main`. After the pull
  request into `dev`, promotion is automatic once the tests and the server boot check pass;
  `main` deploys (backup, rollback images, `docker compose up`, health check).

[![CI/CD fast path](docs/images/ci-cd-fast-path.webp)](docs/CI_CD.md)
- **Alerts:** each user's own Telegram bot; service health goes to the admin
  Monitoring page.

## AI agents (MCP)

Job Watcher serves a remote [MCP](https://modelcontextprotocol.io) endpoint at
`/mcp`, so an agent such as Claude can answer "today's DevOps offers" or "how
healthy is the app?" from the web or a phone. Sign-in is OAuth 2.1 with your
Job Watcher account; the tools are read-only and see only your own data. The tools
and OAuth layer live in
[mcp-integration-for-job-application](https://github.com/Mednj/mcp-integration-for-job-application),
which also runs locally over stdio. In Claude: **Customize > Connectors > Add custom
connector**, URL `https://job-watcher.yndevs.com/mcp` (or your own host), then sign in.

[![OAuth sign-in and tool call](docs/images/mcp-oauth-flow.webp)](docs/images/mcp-oauth-flow.png)

The endpoint is enabled when `MCP_PUBLIC_URL` or `APP_PUBLIC_ORIGIN` holds the public
HTTPS origin; `MCP_REMOTE=off` disables it.

## Application replies (n8n)

Statuses no longer have to be updated by hand. The workflow in
[n8n-gmail-job-watcher](https://github.com/Mednj/n8n-gmail-job-watcher) runs in n8n on the same home
server:

[![An email reply is filtered, read by Claude Haiku and matched with the tracked applications; a clear rejection updates the status, anything else asks on Telegram](docs/images/n8n-application-replies.webp)](docs/images/n8n-application-replies.png)

<sub>Made in Lucidchart, animated afterwards. Click for the still picture.</sub>

It signs in with the **automation key** from **My applications > Automation**: one per account,
revocable, limited to listing that account's applications and changing their status. Job Watcher
itself never reads emails. A trial mode reports what would change before anything is updated. The
workflow has its own tests and the same release path (`dev` → `test` → `pre-prod` → `main`).

## Source availability

Source selection is available in the app, but the integrations do not all have
the same status. A blocked or unavailable source reports an error; it is never
treated as a successful search with zero results.

| Source | Current status | Coverage and limits |
| --- | --- | --- |
| LinkedIn | Available | Public guest results. Searches that share location, contract and experience use one merged, paced query; each check reads one page, and later pages take turns with the newest offers. |
| HelloWork | Available | Public search results; currently reads the newest result page. |
| Welcome to the Jungle | Available | Public search endpoint; returns a limited ranked result window. |
| France Travail | Available | Public search, newest first; reads up to 20 results per check. Includes partner boards such as APEC and Cadremploi. |
| Career Polytech | Available | Public offers, France and native contract filters; first 12 results per check. |
| QuiRecrute | Available with permission | Public French offers; native contract filters and first 20 ranked results per check. |
| Station F | Available | Startup offers in France from jobs.stationf.co; the whole board is read about every minute and matched locally. |
| Company career sites | Public board adapters; access varies | 28 individually selectable employers in a collapsed list. Workday and Microsoft may return access restrictions; see [employer coverage](docs/EMPLOYERS.md). |
| JobTeaser | Experimental browser adapter | Uses the dedicated Chromium profile in Compose; scans up to five pages by default. Challenges must be handled manually. |
| APEC, Indeed, Glassdoor, Monster | Unavailable placeholders | APEC forbids robots, so its offers are read through France Travail instead. No approved search feed is configured. Current direct access tests were denied or challenged; selecting these sources reports an availability error. |

The working adapters can still miss jobs because source results are limited,
search indexing can lag, and site layouts or access policies can change. See
[running and search details](docs/RUNNING.md) and [JobTeaser setup](docs/JOBTEASER.md).

## Run locally with Docker Compose

1. Copy `.env.example` to `.env` and set a long, unique `APP_ACCESS_TOKEN`.
2. Start the app and its dedicated JobTeaser browser:

   ```powershell
   docker compose up --build -d
   ```

3. Open [http://127.0.0.1:8000](http://127.0.0.1:8000). On a fresh database,
   sign in as `admin` with the `APP_ACCESS_TOKEN` value, then change the password.
   New users can register from the sign-in screen.
4. Create a search, choose the available sources, and configure Telegram in
   **Telegram delivery**. Each user supplies their own bot token and chat ID.

Compose stores app data under `./data` and JobTeaser's browser session in the
`jobteaser-profile` volume. The browser viewer is available locally at
`http://127.0.0.1:7900/vnc.html?autoconnect=true&resize=scale`; keep it private.
Back up `./data` and the Compose volume if you need to preserve the browser
session as well as the application database.

For Windows without Docker, setup, Telegram instructions, reliability limits,
and backup guidance are in [docs/RUNNING.md](docs/RUNNING.md).

## Development

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest
python -m ruff check .
```

Tests use synthetic listings and mocked source and Telegram responses; they do
not send real alerts. Browser UI tests are opt-in; see the running guide.

A merge into `dev` is tested, promoted and deployed to the home server automatically
([how it works](docs/CI_CD.md)). Deployment prerequisites and recovery steps are in
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
 
