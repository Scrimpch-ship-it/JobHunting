"""STRETCH GOAL / PLACEHOLDER - Indeed & LinkedIn job-alert email ingestion.

Not built in v1. This module exists to document the intended approach and
reserve the interface, nothing more.

WHY THIS INSTEAD OF SCRAPING
----------------------------
Indeed and LinkedIn both prohibit scraping their sites in their Terms of
Service, so this project deliberately does NOT scrape them. The compliant
alternative is to let *them* send the jobs to *you*: set up saved-search email
alerts on each site, then have this module read those alert emails out of your
own mailbox over IMAP and parse the job links from them. You're only ever
reading email you already received - no site crawling involved.

HOW IT WOULD WORK (when implemented)
------------------------------------
1. In .env, fill in the IMAP_* variables (host, port, user, password, folder).
   Use an app-specific password, not your main account password.
2. Create job alerts on Indeed / LinkedIn for your searches. Optionally route
   them into a dedicated mailbox folder with a filter (e.g. "Job Alerts").
3. This fetcher would:
     - connect over IMAP (imaplib) using TLS,
     - search the configured folder for unseen alert messages from the known
       sender addresses (e.g. alert@indeed.com, jobs-listings@linkedin.com),
     - parse each message body (email + BeautifulSoup) to extract job title,
       company, location and the listing URL,
     - normalise them into storage.Job objects with source "indeed_email" /
       "linkedin_email",
     - mark the messages seen so they aren't re-ingested.
4. It would subclass BaseFetcher exactly like the other sources and be wired
   into fetchers/__init__.build_fetchers() behind an IMAP-credentials check,
   so it stays dormant until you configure it.

Parsing note: alert-email layouts change and differ between senders, so a real
implementation should keep one small parser per sender and fail soft (skip a
message it can't parse) rather than crashing the run.

Leaving this as a documented stub keeps v1 focused while making the eventual
addition a drop-in.
"""

from __future__ import annotations

# Intentionally no implementation in v1. See the module docstring for the plan.

__all__: list = []
