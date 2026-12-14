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
- **Application progress:** explicitly opt in after confirming you applied, then
  manage statuses, dates, notes, and change history in **My applications**. Existing
  applied offers are not added automatically. Gmail sync is not yet connected.

## Architecture and deployment

![Architecture: devices, Anthropic cloud, Cloudflare and the home server](docs/images/architecture.png)

<sub>Made in Lucidchart: [editable version](https://lucid.app/lucidchart/a90eee33-0c9d-46e9-919d-7d346bd908aa/view).</sub>

Job Watcher runs on a **home server** (Ubuntu VM) with Docker Compose: the FastAPI
app (dashboard, REST API, scanner, remote MCP endpoint) and a dedicated Chromium
for JobTeaser. Cloudflare publishes it at
[job-watcher.yndevs.com](https://job-watcher.yndevs.com/) with TLS; nothing runs in a
public cloud.

- **Data:** SQLite on the host (`jobs.sqlite3`; OAuth tokens for the MCP endpoint in
  `mcp-auth.sqlite3`), backed up and integrity-checked before every deployment.
- **CI/CD:** GitHub Actions. Hosted runners lint and test (pytest in parallel, Playwright
  UI tests); a **self-hosted runner on the server** builds and boots the real image in
  isolation and runs the production deploy. A merge into `dev` is live in about 4 minutes.
  Diagrams, tools and safety nets: [docs/CI_CD.md](docs/CI_CD.md).
- **Promotion:** feature branch → `dev` → `test` → `pre-prod` → `main`. After the pull
  request into `dev`, promotion is automatic once the tests and the server boot check pass;
  `main` deploys (backup, rollback images, `docker compose up`, health check).

[![CI/CD fast path](docs/images/ci-cd-fast-path.png)](docs/CI_CD.md)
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

![OAuth sign-in and tool call](docs/images/mcp-oauth-flow.png)

The endpoint is enabled when `MCP_PUBLIC_URL` or `APP_PUBLIC_ORIGIN` holds the public
HTTPS origin; `MCP_REMOTE=off` disables it.

## Source availability

Source selection is available in the app, but the integrations do not all have
the same status. A blocked or unavailable source reports an error; it is never
treated as a successful search with zero results.

| Source | Current status | Coverage and limits |
| --- | --- | --- |
| LinkedIn | Available | Public guest results; limited to the newest result page and a recent-date window. |
| HelloWork | Available | Public search results; currently reads the newest result page. |
| Welcome to the Jungle | Available | Public search endpoint; returns a limited ranked result window. |
| France Travail | Available | Public search; currently reads up to 20 results per check. |
| Career Polytech | Available | Public offers, France and native contract filters; first 12 results per check. |
| QuiRecrute | Available with permission | Public French offers; native contract filters and first 20 ranked results per check. |
| Company career sites | Public board adapters; access varies | 28 individually selectable employers in a collapsed list. Workday and Microsoft may return access restrictions; see [employer coverage](docs/EMPLOYERS.md). |
| JobTeaser | Experimental browser adapter | Uses the dedicated Chromium profile in Compose; scans up to five pages by default. Challenges must be handled manually. |
| APEC, Indeed, Glassdoor, Monster | Unavailable placeholders | No approved search feed is configured. Current direct access tests were denied or challenged; selecting these sources reports an availability error. |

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
 
