"""Shared fetcher interface and helpers.

A fetcher's job is narrow: talk to one source and return a list of
:class:`storage.Job` objects. It does NOT score, dedupe or persist - the
pipeline in ``run.py`` does that. Keeping fetchers dumb means a new source is
just a new subclass.
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from typing import List, Optional

import requests

from storage import Job

log = logging.getLogger("fetchers")

# A real, identifiable User-Agent. Public-sector sites are more forgiving of
# bots that say who they are and how to get in touch.
USER_AGENT = (
    "JobAggregator/1.0 (personal job-search tool; "
    "+https://github.com/ - contact via job board)"
)

DEFAULT_TIMEOUT = 20


class FetcherError(Exception):
    """Raised for source-specific failures worth surfacing in logs."""


class BaseFetcher(ABC):
    """Base class for all job sources.

    Subclasses set ``name`` and implement :meth:`fetch`. Callers should use
    :meth:`safe_fetch`, which guarantees a list is returned even on failure so
    one broken source can't sink the run.
    """

    #: Stable short identifier, stored in the ``source`` column.
    name: str = "base"

    def __init__(self, config: dict):
        self.config = config
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    # --- to implement -------------------------------------------------------
    @abstractmethod
    def fetch(self) -> List[Job]:
        """Fetch and return jobs from this source. May raise."""

    # --- convenience --------------------------------------------------------
    def safe_fetch(self) -> List[Job]:
        """Run :meth:`fetch`, trapping any error and returning [] on failure."""
        try:
            jobs = self.fetch()
            log.info("%s: fetched %d job(s)", self.name, len(jobs))
            return jobs
        except Exception as exc:  # noqa: BLE001 - deliberately broad
            log.error("%s: fetch failed: %s", self.name, exc)
            return []

    # Shared helpers for building queries from config -----------------------
    @property
    def _search(self) -> dict:
        return self.config.get("search", {})

    def queries(self) -> List[str]:
        """All configured search queries (primary + extras)."""
        q = [self._search.get("query", "").strip()]
        q += [x.strip() for x in self._search.get("extra_queries", []) or []]
        return [x for x in q if x]

    def locations(self) -> List[str]:
        return list(self.config.get("locations", {}).get("targets", []) or [])

    def minimum_salary(self) -> Optional[int]:
        val = self.config.get("salary", {}).get("minimum")
        return int(val) if val else None


# ---------------------------------------------------------------------------
# HTML/text helpers used by several fetchers.
# ---------------------------------------------------------------------------
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def strip_html(text: Optional[str]) -> str:
    if not text:
        return ""
    return _WS_RE.sub(" ", _TAG_RE.sub(" ", text)).strip()


def clean(text: Optional[str]) -> str:
    if not text:
        return ""
    return _WS_RE.sub(" ", text).strip()
