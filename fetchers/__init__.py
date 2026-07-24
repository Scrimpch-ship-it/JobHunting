"""Job source fetchers.

Each source lives in its own module and subclasses :class:`BaseFetcher`. The
public entry point is :func:`build_fetchers`, which reads config + environment
and returns the enabled, credential-satisfied fetchers ready to run.

One failing source never breaks the others: ``run.py`` calls each fetcher's
``safe_fetch`` which traps and logs exceptions, returning an empty list.
"""

from __future__ import annotations

import logging
import os
from typing import List

from .base import BaseFetcher, FetcherError
from .reed import ReedFetcher
from .adzuna import AdzunaFetcher
from .regional import build_regional_fetchers

log = logging.getLogger("fetchers")


def build_fetchers(config: dict) -> List[BaseFetcher]:
    """Return the list of enabled fetchers whose credentials are present.

    Sources that are disabled in config, or missing required API keys, are
    skipped with an explanatory log line rather than raising.
    """
    fetchers: List[BaseFetcher] = []
    sources = config.get("sources", {})

    # --- Reed ---------------------------------------------------------------
    if sources.get("reed", {}).get("enabled", True):
        key = os.getenv("REED_API_KEY")
        if key:
            fetchers.append(ReedFetcher(config, api_key=key))
        else:
            log.warning("Reed: REED_API_KEY not set in .env - skipping source")

    # --- Adzuna -------------------------------------------------------------
    if sources.get("adzuna", {}).get("enabled", True):
        app_id = os.getenv("ADZUNA_APP_ID")
        app_key = os.getenv("ADZUNA_APP_KEY")
        if app_id and app_key:
            fetchers.append(AdzunaFetcher(config, app_id=app_id, app_key=app_key))
        else:
            log.warning(
                "Adzuna: ADZUNA_APP_ID / ADZUNA_APP_KEY not set - skipping source"
            )

    # --- Regional (RSS-first, scrape fallback) ------------------------------
    fetchers.extend(build_regional_fetchers(config))

    return fetchers


__all__ = ["BaseFetcher", "FetcherError", "build_fetchers"]
