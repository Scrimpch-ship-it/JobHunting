"""North East Jobs (northeastjobs.org.uk) regional source.

Public jobs portal shared by many North-East councils and public bodies.

Preferred path: set ``sources.regional.nejobs.rss_url`` in config.yaml to a
discovered feed and this fetcher uses it automatically. If no feed is set it
falls back to a polite scrape of the search-results page (``search_url``).

Because portal markup changes over time, ``scrape_jobs`` is written
defensively: it tries a few reasonable selectors and returns whatever it can
confidently identify, logging a warning (via the base class) if it finds
nothing so you know to adjust the selectors here.
"""

from __future__ import annotations

from typing import List
from urllib.parse import urljoin

from storage import Job
from .regional import RegionalFetcher
from .base import clean, strip_html


class NEJobsFetcher(RegionalFetcher):
    name = "nejobs"
    config_key = "nejobs"
    display_name = "North East Jobs"

    def scrape_jobs(self, soup, base_url: str) -> List[Job]:
        jobs: List[Job] = []
        # Common patterns on job-portal result pages: cards/rows each holding
        # a titled link. Try a few container selectors.
        candidates = (
            soup.select(".vacancy, .job, .job-result, .search-result, li.result")
            or soup.select("article")
        )
        for node in candidates:
            link = node.find("a", href=True)
            if not link:
                continue
            title = clean(link.get_text())
            href = link["href"]
            if not title or len(title) < 3:
                continue
            url = urljoin(base_url, href)
            # Employer / location often sit in labelled spans.
            company = _first_text(node, [".employer", ".company", ".organisation"])
            location = _first_text(node, [".location", ".town", ".region"])
            jobs.append(
                Job(
                    source=self.name,
                    external_id=url,  # portal listing URL is stable enough
                    title=title,
                    company=company or self.display_name,
                    location=location or self._guess_location(title),
                    url=url,
                    description=strip_html(str(node)),
                )
            )
        return jobs


def _first_text(node, selectors) -> str:
    for sel in selectors:
        el = node.select_one(sel)
        if el and el.get_text(strip=True):
            return clean(el.get_text())
    return ""
