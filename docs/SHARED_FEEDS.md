# Shared feeds: one query per site, paced by the app

Status: **proposal**. LinkedIn runs it first (PR "The Big LinkedIn Attack"). The other
sites move over one at a time, only after LinkedIn's results are good.

## The rule

1. **Users choose what, not how often.** A search says which keywords, places, contracts
   and sites it wants. How often a site is checked is the app's decision, per site.
2. **One query per site.** All enabled searches for a site, from every account, are served
   by one shared query (keywords joined with OR where the site supports it).
3. **Filter on our side.** Each search keeps only the listings that match its own keywords,
   exclusions, contract, city and experience.
4. **A request budget per site**, spread evenly over the hour, with longer waits after each
   "too many requests" answer in a row (5, 10, 20, 30 minutes).
5. **Short windows read to the end**, plus a periodic wider sweep that logs and alerts on
   any offer the fast path missed. That sweep is how we prove the shared query loses nothing.

## How to judge a site (before and after)

From Monitoring > Check history, over at least 48 hours:

- success rate and 429/blocked count
- average and longest time between successful checks
- offers per day, and the median time from publication to alert
- for sites with a sweep: offers the sweep found that the fast path missed (target 0)

A site stays on the shared feed only if blocks drop and offers per day do not.

## Order and site notes

| Order | Site | Supports OR / shared query | Notes |
|---|---|---|---|
| 1 | LinkedIn | yes (guest search) | live first; budget 15/h |
| 2 | HelloWork | to check (`k=` keywords) | contract and experience are native filters; can move to our side |
| 3 | Workday career sites (Adobe, HP, IQVIA, Kyndryl, Lilly, PwC, Sanofi, Stryker, Airbus) | empty `searchText` already returns newest first | one request per board per round instead of one per search; mostly 429 today |
| 4 | Welcome to the Jungle | to check | |
| 5 | France Travail | API supports several keywords | |
| 6 | JobTeaser | dedicated browser | one page load per round instead of per search |
| — | Other company career sites | mostly one listing per board | already close to one request per round |

## Removing the interval picker

Once at least three sites run on shared feeds, the "Check every" field in New search is
removed and existing intervals are ignored. Until then, the form explains which sites
run on their own schedule.
