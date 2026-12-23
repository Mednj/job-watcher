# How the CI/CD pipeline works

A change merged into `dev` is live on [job-watcher.yndevs.com](https://job-watcher.yndevs.com/)
in **about 4 minutes**. It is tested once on GitHub's cloud runner while the home server builds and
boots the real image in isolation. When both pass, the same commit moves through `test`, `pre-prod`
and `main` automatically and is deployed.

<p>
  <img src="https://img.shields.io/badge/CI%2FCD-GitHub_Actions-2088FF?logo=githubactions&logoColor=white" alt="GitHub Actions"/>
  <img src="https://img.shields.io/badge/Runner-self--hosted_home_server-E95420?logo=ubuntu&logoColor=white" alt="Self-hosted runner"/>
  <img src="https://img.shields.io/badge/Containers-Docker_%2B_Compose-2496ED?logo=docker&logoColor=white" alt="Docker"/>
  <img src="https://img.shields.io/badge/Tests-pytest_%2B_xdist-0A9EDC?logo=pytest&logoColor=white" alt="pytest"/>
  <img src="https://img.shields.io/badge/UI_tests-Playwright_%2B_Chromium-2EAD33?logo=playwright&logoColor=white" alt="Playwright"/>
  <img src="https://img.shields.io/badge/Lint-Ruff-D7FF64?logo=ruff&logoColor=black" alt="Ruff"/>
</p>

No Jenkins, GitLab CI or cloud hosting is involved: everything is GitHub Actions, and the only
machine outside GitHub is the home server that also runs production.

## The pipeline at a glance

[![Fast path: tested once, live about 4 minutes after a merge into dev](images/ci-cd-fast-path.webp)](images/ci-cd-fast-path.png)

<sub>The diagrams on this page are made in Lucidchart and animated afterwards. Click one for the still picture.</sub>

If either check on `dev` fails, nothing moves and the run turns red.

☁️ = GitHub-hosted runner (`ubuntu-24.04`, 4 CPUs) · 🏠 = self-hosted runner on the home server
(labels `self-hosted, Linux, X64, job-watcher`), the same machine as production.

## What happens on each branch

| Branch | Trigger | Where it runs | What it does | Time |
|---|---|---|---|---|
| `codex/*` feature | pull request into `dev` | ☁️ GitHub runner | Ruff, full pytest suite in parallel with UI tests in Chromium, build both images with a layer cache | ~1.5 min |
| `dev` | merge of that pull request | ☁️ + 🏠 in parallel | Tests on the exact merged commit, plus the isolated image build and boot on the server | ~1.5 min |
| `test`, `pre-prod` | moved automatically | ☁️ | Fast-forwarded to the verified commit; no extra run | seconds |
| `main` | moved automatically, then a dispatched run | 🏠 | `scripts/deploy.sh`: backup, rollback images, Compose rebuild, health wait | ~1 min |

A run on a commit that already passed **Tests and Docker builds** skips the suite instead of repeating it.

## One release, minute by minute

[![One release in 14 steps, from the pull request to the healthy containers, about 4 minutes after the merge](images/ci-cd-release-steps.webp)](images/ci-cd-release-steps.png)

## Where it runs

[![GitHub Actions uses a hosted runner in the cloud and a self-hosted runner on the home server, which deploys Job Watcher with Docker Compose and releases the n8n workflow](images/ci-cd-where-it-runs.webp)](images/ci-cd-where-it-runs.png)

The runner on the server only connects **out** to GitHub to pick up jobs; GitHub never logs in to the
server. Secrets for production stay in `/etc/job-watcher.env` on the server and are never printed.

## The n8n workflow is released from here too

[n8n-gmail-job-watcher](https://github.com/Mednj/n8n-gmail-job-watcher) updates application statuses
from Gmail. It lives in its own repository with the same four branches, and is released by this
repository's runner: `.github/workflows/n8n-release.yml` looks at its `main` twice an hour, runs any new
tested commit in a throwaway copy of the server's n8n, then releases it. **Run workflow** on that page
releases at once. It never restarts Job Watcher. Details:
[its CI/CD guide](https://github.com/Mednj/n8n-gmail-job-watcher/blob/main/docs/CI_CD.md). The two only
meet at the REST API, so a change to `/api/applications` or to its status route must keep working for
the automation key.

## Tools

| Tool | Role in the pipeline |
|---|---|
| **GitHub Actions** | The CI/CD engine: one workflow, `.github/workflows/test.yml`, with jobs `gate`, `test`, `docker`, `checks`, `preprod`, `promote`, `deploy` |
| **GitHub-hosted runner** (`ubuntu-24.04`) | Lint, tests and image builds for every pull request and every merge into `dev` |
| **Self-hosted runner** on the home server | Isolated pre-production boot check and the production deploy |
| **Python 3.13** + **pip** | Runtime and dependencies (`requirements*.txt`), cached between runs |
| **Ruff** | Lint (`ruff check .`) |
| **pytest** + **pytest-xdist** | Test suite, run in parallel on all CPUs (`-n auto`) |
| **Playwright** + **Chromium** (headless shell) | Browser UI tests that drive the real dashboard |
| **Docker** + **BuildKit / Buildx** | Builds the app image (`Dockerfile`) and the JobTeaser browser image (`docker/Dockerfile.browser`), with a GitHub Actions layer cache on the hosted runner |
| **Docker Compose** | Runs production (`compose.yaml`): the `watcher` app and the `jobteaser-browser` container |
| **Bash scripts** | `scripts/verify-preprod.sh` (isolated build and boot), `scripts/deploy.sh` (backup, rollback images, rollout, health wait) |
| **SQLite backup API** | Consistent, integrity-checked database backup before every deploy |
| **GitHub CLI** (`gh`) | Inside the workflow: finds earlier results for a commit and starts the deploy run |
| **Cloudflare** | Publishes the app at job-watcher.yndevs.com with TLS (outside the pipeline) |

## Safety nets that stay

- Nothing reaches `main` unless both the hosted tests and the server boot check passed for that exact commit.
- Branches only move forward. If one is not an ancestor of the new commit, nothing moves and the run fails; nothing is force-pushed.
- Every deploy backs up the database, checks its integrity, and tags the running images for rollback
  ([DEPLOYMENT.md](DEPLOYMENT.md)). The five newest rollback images and ten newest backups are kept.
- The pre-production container has no network, no published ports, no production data and no credentials.
- `DEPLOYMENT_ENABLED` and the `production` environment still gate deployment.

## Stopping or doing it by hand

- **Hold a change at `dev`:** put `[no-prod]` in the pull request title, or set the repository variable
  `AUTO_PROMOTE` to `false`.
- **Releases that change `.github/workflows`:** GitHub's workflow token cannot push them, so promotion
  stops with an error. Fast-forward `test`, `pre-prod` and `main` to the verified `dev` commit with a
  normal account; the push to `main` deploys.
- **Manual path:** pull requests into `test`, `pre-prod` and `main` still run the same checks, a push to
  `pre-prod` runs the server check, and a push to `main` deploys. See [PROMOTION.md](PROMOTION.md).

## Before and after

Before the fast path, every branch repeated the same tests and two of those runs happened on the
home server, about ten times slower than on GitHub:

[![Before: one change was tested 8 times and took 50 to 65 minutes to go live](images/ci-cd-before.webp)](images/ci-cd-before.png)

| | Before (Dec 2026) | Fast path |
|---|---|---|
| Test runs per release | 8 | 1 (plus the pull request) |
| Tests on the home server | twice, 9 to 14 min each | never |
| Promotion | 3 pull requests merged by hand | automatic |
| Merge into `dev` → live | 35 to 50 min | ~4 min |
| Feature branch → live | 50 to 65 min | ~5 to 6 min |
