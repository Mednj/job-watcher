# Development and promotion

`main` remains the production branch. Creating development branches does not
restart or replace the production app. The existing production deployment gate,
runner label, backup script, and production environment stay in place.
The requested `prod` branch initially points to the same baseline as `main`.
It is a reference branch only: pushes to `prod` do not deploy. Moving production
deployment from `main` to `prod` is a separate migration, not part of this change.

Promotion order: feature branch -> `dev` -> `test` -> `pre-prod` -> `main`.
Since December 2026 the promotion after `dev` is automatic (the fast path, about
3 to 4 minutes from a merge into `dev` to production):

- Feature branches: open a pull request into `dev`. Its run lints and tests the
  merge result on GitHub's runner (tests in parallel), and builds both Docker
  images with a layer cache. Merge only when "Tests and Docker builds" is green.
- Merge into `dev`: one run tests that exact commit on GitHub's runner and, at
  the same time, builds the real app image on the dedicated server and boots it in
  isolation (`scripts/verify-preprod.sh`). When both pass, the run fast-forwards
  `test`, `pre-prod` and `main` to that same commit in one atomic push and
  dispatches a run on `main`, which deploys it. Production therefore always runs
  a commit that passed both checks.
- A run on a commit that already passed "Tests and Docker builds" in an earlier
  run skips the suite instead of repeating it.
- To stop a release at `dev`, put `[no-prod]` in the pull request title, or set the
  repository variable `AUTO_PROMOTE` to `false`. `DEPLOYMENT_ENABLED` and the
  `production` environment still control deployment.
- The branches only move forward. If any of them is not an ancestor of the new
  commit, nothing moves and the promote job fails; it never force-pushes.
- A release that changes `.github/workflows` cannot be pushed by the workflow
  token, so the promote job stops with an error. Promote it by hand: fast-forward
  `test`, `pre-prod` and `main` to the verified `dev` commit with a normal account
  (`git push origin <sha>:test <sha>:pre-prod <sha>:main`); the push to `main`
  deploys it.
- The manual path still works: pull requests into `test`, `pre-prod` and `main`
  run the same checks, a push to `pre-prod` runs the server check, and a push to
  `main` deploys after the checks pass.

These are Git branches, not four persistent running copies of the watcher.

The server verification script is `bash scripts/verify-preprod.sh`. It first
prints current addresses and the production project's container status, then
checks the external root URL. It never reads `/etc/job-watcher.env` or resolves
production Compose configuration. It uses a separate image name and a separate
checkout. It no longer reruns the test suite on the server (that took 13 to 14
minutes on one CPU for the same tests GitHub's runner had already passed); the
suite can still be run there by hand with `docker/Dockerfile.verify`. The
ephemeral app smoke container has its own
tmpfs database, no networking, no published ports, no saved searches or Telegram
credentials, and is removed on exit. It does not run a second monitor against
the production database or make live LinkedIn requests. Builds use outbound
networking to install dependencies; test execution does not.

Passing pre-production verifies application behavior on the server, not that
LinkedIn has lifted a live restriction. Live recovery can only be assessed after
an authorized production rollout over actual request cycles.

Before any production deployment, recheck the current DHCP-managed LAN address,
Compose health, and https://job-watcher.yndevs.com/. Follow DEPLOYMENT.md for
backup and rollback. Do not use any PS5 Deal Watcher resources.

Branch protection and required environment reviewers are separate GitHub
settings; branch creation alone does not enforce promotion or approvals.
