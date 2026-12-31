"""Fixed employer career boards; no user-supplied request destinations."""

EMPLOYERS = {
    "amazon": {
        "name": "Amazon",
        "kind": "amazon",
        "url": "https://www.amazon.jobs/en/search.json",
        "host": "www.amazon.jobs",
    },
    "worldline": {
        "name": "Worldline",
        "kind": "rss",
        "url": "https://jobs.worldline.com/services/rss/job/",
        "host": "jobs.worldline.com",
    },
    "deezer": {
        "name": "Deezer",
        "kind": "teamtailor",
        "url": "https://deezer.teamtailor.com/jobs",
        "host": "deezer.teamtailor.com",
    },
    "ubisoft": {
        "name": "Ubisoft",
        "kind": "smart",
        "url": "https://api.smartrecruiters.com/v1/companies/Ubisoft2/postings",
        "host": "jobs.smartrecruiters.com",
    },
    "sanofi": {
        "name": "Sanofi",
        "kind": "workday",
        "url": "https://sanofi.wd3.myworkdayjobs.com/wday/cxs/sanofi/SanofiCareers/jobs",
        "host": "sanofi.wd3.myworkdayjobs.com",
    },
    "bcg": {
        "name": "BCG",
        "kind": "phenom",
        "url": "https://careers.bcg.com/global/en/search-results",
        "host": "careers.bcg.com",
    },
    "schneider": {
        "name": "Schneider Electric",
        "kind": "jibe",
        "url": "https://careers.se.com/api/jobs",
        "host": "careers.se.com",
    },
    "airbus": {
        "name": "Airbus",
        "kind": "workday",
        "url": "https://ag.wd3.myworkdayjobs.com/wday/cxs/ag/Airbus/jobs",
        "host": "ag.wd3.myworkdayjobs.com",
    },
    "alstom": {
        "name": "Alstom",
        "kind": "successfactors",
        "url": "https://jobsearch.alstom.com/search/",
        "host": "jobsearch.alstom.com",
    },
    "apple": {
        "name": "Apple",
        "kind": "apple",
        "url": "https://jobs.apple.com/en-us/search",
        "host": "jobs.apple.com",
    },
    "hp": {
        "name": "HP",
        "kind": "workday",
        "url": "https://hp.wd5.myworkdayjobs.com/wday/cxs/hp/ExternalCareerSite/jobs",
        "host": "hp.wd5.myworkdayjobs.com",
    },
    "pwc": {
        "name": "PwC",
        "kind": "workday",
        "url": "https://pwc.wd3.myworkdayjobs.com/wday/cxs/pwc/Global_Experienced_Careers/jobs",
        # Internships are published on a separate board.
        "stage_url": "https://pwc.wd3.myworkdayjobs.com/wday/cxs/pwc/Global_Campus_Careers/jobs",
        "host": "pwc.wd3.myworkdayjobs.com",
        # PwC's boards have no country filter, only offices.
        "french_offices": (
            "bordeaux", "grenoble", "lille", "lyon", "marseille", "montpellier", "nantes",
            "neuilly-sur-seine", "nice", "paris", "rennes", "rouen", "strasbourg", "toulouse",
        ),
    },
    "kyndryl": {
        "name": "Kyndryl",
        # Kyndryl left Workday on 2026-12-09. This is the RSS feed its search page offers.
        "kind": "avature_rss",
        "url": "https://kyndryl.avature.net/fr_FR/careersmarketplace/SearchJobs/",
        "host": "kyndryl.avature.net",
    },
    "microsoft": {
        "name": "Microsoft",
        "kind": "eightfold",
        "url": "https://apply.careers.microsoft.com/api/pcsx/search",
        "host": "apply.careers.microsoft.com",
    },
    "technipfmc": {
        "name": "TechnipFMC",
        "kind": "successfactors",
        "url": "https://careers.technipfmc.com/search/",
        "host": "careers.technipfmc.com",
    },
    "stryker": {
        "name": "Stryker",
        "kind": "workday",
        "url": "https://stryker.wd1.myworkdayjobs.com/wday/cxs/stryker/StrykerCareers/jobs",
        "host": "stryker.wd1.myworkdayjobs.com",
    },
    "ey": {
        "name": "EY",
        "kind": "successfactors",
        "url": "https://careers.ey.com/search/",
        "host": "careers.ey.com",
    },
    "slb": {
        "name": "SLB",
        "kind": "eightfold",
        "url": "https://apply.slb.com/api/pcsx/search",
        "host": "apply.slb.com",
    },
    "lilly": {
        "name": "Eli Lilly and Company",
        "kind": "workday",
        "url": "https://lilly.wd5.myworkdayjobs.com/wday/cxs/lilly/LLY/jobs",
        "host": "lilly.wd5.myworkdayjobs.com",
    },
    "iqvia": {
        "name": "IQVIA",
        "kind": "workday",
        "url": "https://iqvia.wd1.myworkdayjobs.com/wday/cxs/iqvia/IQVIA/jobs",
        "host": "iqvia.wd1.myworkdayjobs.com",
    },
    "adobe": {
        "name": "Adobe",
        "kind": "workday",
        "url": "https://adobe.wd5.myworkdayjobs.com/wday/cxs/adobe/external_experienced/jobs",
        "host": "adobe.wd5.myworkdayjobs.com",
    },
    "siemens": {
        "name": "Siemens",
        "kind": "siemens",
        "url": "https://jobs.siemens.com/en_US/externaljobs/SearchJobs/",
        "host": "jobs.siemens.com",
    },
    "google": {
        "name": "Google",
        "kind": "google",
        "url": "https://www.google.com/about/careers/applications/jobs/results/",
        "host": "www.google.com",
    },
    "salesforce": {
        "name": "Salesforce",
        "kind": "workday",
        "url": "https://salesforce.wd12.myworkdayjobs.com/wday/cxs/salesforce/External_Career_Site/jobs",
        "host": "salesforce.wd12.myworkdayjobs.com",
    },
    "datadog": {
        "name": "Datadog",
        "kind": "greenhouse",
        "url": "https://boards-api.greenhouse.io/v1/boards/datadog/jobs",
        "host": "careers.datadoghq.com",
    },
    "backmarket": {
        "name": "Back Market",
        "kind": "ashby",
        "url": "https://api.ashbyhq.com/posting-api/job-board/backmarket",
        "host": "jobs.ashbyhq.com",
    },
    "qonto": {
        "name": "Qonto",
        "kind": "ashby",
        "url": "https://api.ashbyhq.com/posting-api/job-board/qonto",
        "host": "jobs.ashbyhq.com",
    },
    "wavestone": {
        "name": "Wavestone",
        "kind": "smart",
        "url": "https://api.smartrecruiters.com/v1/companies/Wavestone1/postings",
        "host": "jobs.smartrecruiters.com",
    },
}

# Career sites switched off because they do not answer at all. Searches keep them
# selected but send them no request. To resume one, remove its line and release.
PAUSED = {
    # HTTP 422 or 429 (security check) on every request ever logged, since 2026-12-12.
    "lilly": "The site refuses every automated check",
    # No answer from any network since 2026-12-17 17:13 Paris; it worked before that.
    "schneider": "The site has not answered since 17 December 2026",
}
