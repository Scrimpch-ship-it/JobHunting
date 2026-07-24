"""Tees Valley Combined Authority regional source.

Set ``sources.regional.tees_valley.rss_url`` in config.yaml to use a feed;
otherwise this scrapes the "work for us" page defined by ``search_url``.

Selectors are best-effort and defensive - adjust ``scrape_jobs`` here if the
authority changes its markup.
"""

from __future__ import annotations

from typing import List
from urllib.parse import urljoin

from storage import Job
from .regional import RegionalFetcher
from .base import clean, strip_html


class TeesValleyFetcher(RegionalFetcher):
    name = "tees_valley"
    config_key = "tees_valley"
    display_name = "Tees Valley Combined Authority"

    def scrape_jobs(self, soup, base_url: str) -> List[Job]:
        jobs: List[Job] = []
        candidates = (
            soup.select(".vacancy, .job, .job-listing, .vacancy-item, .search-result")
            or soup.select("article")
            or soup.select("main a[href]")
        )
        seen = set()
        for node in candidates:
            link = node if node.name == "a" else node.find("a", href=True)
            if not link or not link.get("href"):
                continue
            title = clean(link.get_text())
            # Filter obvious non-job links from the generic <a> fallback.
            if not title or len(title) < 5:
                continue
            url = urljoin(base_url, link["href"])
            if url in seen:
                continue
            seen.add(url)
            jobs.append(
                Job(
                    source=self.name,
                    external_id=url,
                    title=title,
                    company=self.display_name,
                    location="Tees Valley",
                    url=url,
                    description=strip_html(str(node)),
                )
            )
        return jobs
