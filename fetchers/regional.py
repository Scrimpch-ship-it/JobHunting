"""Base machinery for regional job sources (RSS-first, polite-scrape fallback).

Each regional source lives in its own module (``nejobs.py``, ``durham.py``,
``tees_valley.py``) and subclasses :class:`RegionalFetcher`. To add a new
regional source later:

    1. Copy one of the existing modules, subclass ``RegionalFetcher``.
    2. Give it a unique ``name`` and a ``config_key`` matching a block under
       ``sources.regional`` in config.yaml.
    3. Implement ``scrape_jobs(soup, base_url)`` for the scrape fallback.
    4. Register the class in ``REGIONAL_FETCHERS`` at the bottom of this file.

The base handles the shared, boring, important stuff: reading the feed if one
is configured, checking robots.txt before scraping, sending a real User-Agent,
and sleeping between requests.
"""

from __future__ import annotations

import logging
import time
from typing import List, Optional
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from storage import Job
from .base import BaseFetcher, USER_AGENT, DEFAULT_TIMEOUT, clean, strip_html

log = logging.getLogger("fetchers")

try:
    import feedparser  # type: ignore
except ImportError:  # pragma: no cover
    feedparser = None

try:
    from bs4 import BeautifulSoup  # type: ignore
except ImportError:  # pragma: no cover
    BeautifulSoup = None


class RegionalFetcher(BaseFetcher):
    """A regional source that prefers an RSS/Atom feed and falls back to a
    polite scrape of its public search-results page."""

    #: Must match a key under ``sources.regional`` in config.yaml.
    config_key: str = ""
    #: Human-readable label used in logs/UI.
    display_name: str = ""

    def __init__(self, config: dict):
        super().__init__(config)
        block = (
            config.get("sources", {})
            .get("regional", {})
            .get(self.config_key, {})
        )
        self.rss_url: str = (block.get("rss_url") or "").strip()
        self.search_url: str = (block.get("search_url") or "").strip()
        self.delay: float = float(block.get("request_delay_seconds", 3))
        self._robots_cache: dict[str, RobotFileParser] = {}

    # --- public entry -------------------------------------------------------
    def fetch(self) -> List[Job]:
        if self.rss_url:
            log.info("%s: using RSS feed %s", self.name, self.rss_url)
            return self._fetch_rss()
        if self.search_url:
            log.info("%s: no RSS configured, scraping %s", self.name, self.search_url)
            return self._fetch_scrape()
        log.warning("%s: neither rss_url nor search_url configured", self.name)
        return []

    # --- RSS ----------------------------------------------------------------
    def _fetch_rss(self) -> List[Job]:
        if feedparser is None:
            raise RuntimeError("feedparser not installed; run pip install feedparser")
        parsed = feedparser.parse(
            self.rss_url, request_headers={"User-Agent": USER_AGENT}
        )
        jobs: List[Job] = []
        for entry in parsed.entries:
            job = self._rss_entry_to_job(entry)
            if job:
                jobs.append(job)
        return jobs

    def _rss_entry_to_job(self, entry) -> Optional[Job]:
        title = clean(getattr(entry, "title", ""))
        link = getattr(entry, "link", "")
        if not title or not link:
            return None
        summary = strip_html(
            getattr(entry, "summary", "") or getattr(entry, "description", "")
        )
        # Best-effort published date -> ISO.
        posted = None
        if getattr(entry, "published_parsed", None):
            t = entry.published_parsed
            posted = f"{t.tm_year:04d}-{t.tm_mon:02d}-{t.tm_mday:02d}"
        external_id = getattr(entry, "id", "") or link
        return Job(
            source=self.name,
            external_id=str(external_id),
            title=title,
            company=self.display_name,  # feeds rarely separate employer
            location=self._guess_location(f"{title} {summary}"),
            url=link,
            description=summary,
            posted_date=posted,
        )

    # --- Scrape fallback ----------------------------------------------------
    def _fetch_scrape(self) -> List[Job]:
        if BeautifulSoup is None:
            raise RuntimeError(
                "beautifulsoup4 not installed; run pip install beautifulsoup4"
            )
        if not self._robots_allows(self.search_url):
            log.warning(
                "%s: robots.txt disallows scraping %s - skipping (add an RSS "
                "URL to config.yaml instead)",
                self.name,
                self.search_url,
            )
            return []

        time.sleep(self.delay)  # be gentle before the first hit
        resp = self.session.get(self.search_url, timeout=DEFAULT_TIMEOUT)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        base_url = f"{urlparse(self.search_url).scheme}://{urlparse(self.search_url).netloc}"
        jobs = self.scrape_jobs(soup, base_url)
        if not jobs:
            log.warning(
                "%s: scrape returned no jobs. The site markup may have changed - "
                "adjust scrape_jobs() in fetchers/%s.py, or set an rss_url.",
                self.name,
                self.config_key,
            )
        return jobs

    def scrape_jobs(self, soup, base_url: str) -> List[Job]:  # pragma: no cover
        """Parse jobs from a search-results page. Override in subclasses."""
        raise NotImplementedError

    # --- helpers ------------------------------------------------------------
    def _robots_allows(self, url: str) -> bool:
        """Check the site's robots.txt for our User-Agent before scraping."""
        parts = urlparse(url)
        root = f"{parts.scheme}://{parts.netloc}"
        rp = self._robots_cache.get(root)
        if rp is None:
            rp = RobotFileParser()
            rp.set_url(urljoin(root, "/robots.txt"))
            try:
                rp.read()
            except Exception as exc:  # noqa: BLE001
                # If robots.txt can't be fetched, err on the side of caution
                # for an unknown host but allow it (many councils have none).
                log.info("%s: could not read robots.txt (%s); proceeding", self.name, exc)
                rp = None  # type: ignore
            self._robots_cache[root] = rp  # type: ignore
        if rp is None:
            return True
        return rp.can_fetch(USER_AGENT, url)

    def _guess_location(self, text: str) -> str:
        """Pick the first configured location term that appears in the text."""
        low = (text or "").lower()
        for term in self.config.get("locations", {}).get("match_terms", []) or []:
            if term.lower() in low:
                return term.title()
        return self.display_name


# ---------------------------------------------------------------------------
# Registry. Import subclasses here and list them.
# ---------------------------------------------------------------------------
def build_regional_fetchers(config: dict) -> List[RegionalFetcher]:
    """Instantiate every enabled regional fetcher from the registry."""
    from .nejobs import NEJobsFetcher
    from .durham import DurhamFetcher
    from .tees_valley import TeesValleyFetcher

    registry = [NEJobsFetcher, DurhamFetcher, TeesValleyFetcher]
    regional_cfg = config.get("sources", {}).get("regional", {})

    fetchers: List[RegionalFetcher] = []
    for cls in registry:
        block = regional_cfg.get(cls.config_key, {})
        if block.get("enabled", True):
            fetchers.append(cls(config))
        else:
            log.info("%s: disabled in config", cls.name)
    return fetchers
