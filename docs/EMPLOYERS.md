# Employer career boards

Company career sites are separate sources, selectable per account and per search.
Open **Company career sites** in the search editor to show the compact, searchable,
scrollable list. It starts collapsed; the selected count remains visible. Employers
are unchecked for new searches, and existing saved selections are preserved.
The dashboard connection section is also collapsible. Applying and application
tracking open links only on the configured HTTPS career-board hosts.

## Boards

| Format | Employers | Result window |
| --- | --- | --- |
| Amazon public search JSON | Amazon | First 50, newest first, France scope |
| Public RSS | Worldline | Provider's feed window, matched locally; cached by provider |
| Teamtailor public listing | Deezer | First visible listing window; Paris/Bordeaux locations |
| SmartRecruiters public posting API | Ubisoft, Wavestone | First 50 keyword results, France scope |
| Workday public search | Sanofi, Airbus, HP, PwC, Stryker, Eli Lilly and Company, IQVIA, Adobe, Salesforce | Every internship in France, newest first, read once for all internship searches and back to the last known offer (up to 5 pages). Other contracts: keyword results in France. PwC has no country filter, so its French offices are used |
| Phenom public search state | BCG | First ranked result window, France scope |
| Public career search JSON | Schneider Electric | First 20 keyword results, France scope |
| SuccessFactors public search | Alstom, TechnipFMC, EY | First result page, newest first; France country filter and local country check |
| Apple public search listing | Apple | First 20, newest first, France scope |
| Google public search state | Google | First result page; includes French locations hidden on cards |
| Eightfold public career search | Microsoft, SLB | First ranked result window, France scope |
| Avature RSS feed | Kyndryl | France, early careers for internship searches; the feed holds 20 offers, oldest first |
| Avature public listing | Siemens | First keyword result page; local France check |
| Greenhouse public job-board API | Datadog | Published board, filtered locally |
| Ashby public job-posting API | Back Market, Qonto | Published board, including French secondary locations |

## Paused boards

Boards listed in `PAUSED` (`app/employer_catalog.py`) receive no request and raise no
incident. Searches keep them selected, and the dashboard shows them as "Paused" with the
reason. Paused since 2026-12-31: Eli Lilly (refused every check ever logged) and
Schneider Electric (no answer from any network since 2026-12-17; try
`https://careers.se.com/api/jobs` before resuming). To resume one, remove its line and
release.

## Access and matching limits

Read-only checks on 2026-12-07 returned valid search responses from 22 boards:
Amazon, Worldline, Deezer, Ubisoft, Sanofi, BCG, Schneider Electric, Alstom, Apple,
PwC, TechnipFMC, Stryker, EY, SLB, Microsoft, Siemens, Google, Salesforce, Datadog,
Back Market, Qonto and Wavestone. Some windows contained no matching internships.
Airbus, HP, Kyndryl, Eli Lilly, IQVIA and Adobe returned HTTP 429 from this computer.
Their readers are implemented, but working access from the production server is
not guaranteed. Each actual scan reports its own outcome.
HTTP 403/429/999 preserves Retry-After and source cooldowns. Changed responses,
challenge pages and malformed listings report errors, never a successful empty
scan. No login, CAPTCHA handling, proxies or access bypass is implemented.

These are public career-site readers, not contractual feed integrations. URLs
and schemas can change. Coverage is bounded: an eligible job outside the first
window can be missed. A successful zero count means no matching offer in that
window, not that the employer has no openings. Unknown or ambiguous countries
on global boards are excluded. When Workday offers a France filter, a bare city or
'N Locations' is accepted because the request itself was limited to France.

Workday boards and Kyndryl's feed are read every 5 minutes (`SHARED_BOARD_GAP_SECONDS`):
one request serves every internship search of every account.

Title keywords, city text, exclusions and account-specific recruiter bans use
the existing pipeline. Experience filtering is unavailable and reports an error.
For broad IT + Stage searches, boards with public keyword search use Stage or Intern
where appropriate to narrow their result window. French/English title differences
can still omit offers. Stage requires explicit internship evidence and rejects senior/lead roles and
other contracts. Other contracts require a matching label; a full-time schedule
is not classified as CDI. Explicit apprenticeship titles take precedence over a
provider's generic Intern category. Unknown contracts remain Not listed.
Publication labels are retained as supplied. Recognizable calendar dates retain
day precision; no publication timestamp is invented from the time of a scan.

Selecting an employer does not send an application or change its native alerts.
Only matching discoveries enter the owning account's normal Telegram queue.

## Public API references

- [Ashby job postings](https://developers.ashbyhq.com/docs/public-job-posting-api)
- [Greenhouse job boards](https://docs.greenhouse.io/job-board.html)
- [Ubisoft public board](https://careers.smartrecruiters.com/ubisoft2)
- [Amazon search](https://www.amazon.jobs/en/search)
- [Apple France search](https://jobs.apple.com/en-us/search?location=france-FRAC)
