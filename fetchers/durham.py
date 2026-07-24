"""Durham County Council jobs regional source.

Set ``sources.regional.durham.rss_url`` in config.yaml to use a feed;
otherwise this scrapes the council jobs page defined by ``search_url``.

Selectors are best-effort and defensive - adjust ``scrape_jobs`` here if the
council changes its markup.
"""

from __future__ import annotations

from typing import List
from urllib.parse import urljoin

from storage import Job
from .regional import RegionalFetcher
from .base import clean, strip_html


class DurhamFetcher(RegionalFetcher):
    name = "durham"
    config_key = "durham"
    display_name = "Durham County Council"

    def scrape_jobs(self, soup, base_url: str) -> List[Job]:
        jobs: List[Job] = []
        candidates = (
            soup.select(".vacancy, .job, .job-listing, .search-result, li.result")
            or soup.select("article")
            or soup.select("table.jobs tr")
        )
        for node in candidates:
            link = node.find("a", href=True)
            if not link:
                continue
            title = clean(link.get_text())
            if not title or len(title) < 3:
                continue
            url = urljoin(base_url, link["href"])
            location = _first_text(node, [".location", ".town"])
            jobs.append(
                Job(
                    source=self.name,
                    external_id=url,
                    title=title,
                    company=self.display_name,
                    location=location or "Durham",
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
