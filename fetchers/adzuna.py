"""Adzuna API fetcher.

Docs / free app credentials: https://developer.adzuna.com/

Auth is via query-string app_id + app_key. We hit the GB endpoint by default
(configurable) and issue one request per (query x location).
"""

from __future__ import annotations

from typing import List

from storage import Job
from .base import BaseFetcher, FetcherError, strip_html, clean, DEFAULT_TIMEOUT

# Country goes in the path, e.g. .../jobs/gb/search/1
ADZUNA_TEMPLATE = "https://api.adzuna.com/v1/api/jobs/{country}/search/1"


class AdzunaFetcher(BaseFetcher):
    name = "adzuna"

    def __init__(self, config: dict, app_id: str, app_key: str):
        super().__init__(config)
        self.app_id = app_id
        self.app_key = app_key
        src = config.get("sources", {}).get("adzuna", {})
        self.country = str(src.get("country", "gb")).lower()
        self.results_per_query = int(src.get("results_per_query", 50))

    def fetch(self) -> List[Job]:
        jobs: dict[str, Job] = {}
        queries = self.queries() or [""]
        locations = self.locations() or [""]
        min_salary = self.minimum_salary()
        endpoint = ADZUNA_TEMPLATE.format(country=self.country)

        for query in queries:
            for location in locations:
                for job in self._search_one(endpoint, query, location, min_salary):
                    jobs[job.external_id] = job
        return list(jobs.values())

    def _search_one(self, endpoint, query, location, min_salary) -> List[Job]:
        params = {
            "app_id": self.app_id,
            "app_key": self.app_key,
            "results_per_page": min(self.results_per_query, 50),
            "what": query,
            "content-type": "application/json",
        }
        if location:
            params["where"] = location
        if min_salary:
            params["salary_min"] = int(min_salary)

        resp = self.session.get(endpoint, params=params, timeout=DEFAULT_TIMEOUT)
        if resp.status_code in (401, 403):
            raise FetcherError(
                "Adzuna rejected credentials "
                f"({resp.status_code}). Check ADZUNA_APP_ID / ADZUNA_APP_KEY."
            )
        resp.raise_for_status()
        payload = resp.json()

        out: List[Job] = []
        for item in payload.get("results", []):
            out.append(self._to_job(item))
        return out

    def _to_job(self, item: dict) -> Job:
        company = ""
        if isinstance(item.get("company"), dict):
            company = clean(item["company"].get("display_name"))
        location = ""
        if isinstance(item.get("location"), dict):
            location = clean(item["location"].get("display_name"))

        return Job(
            source=self.name,
            external_id=str(item.get("id")),
            title=clean(item.get("title")),
            company=company,
            location=location,
            salary_min=_num(item.get("salary_min")),
            salary_max=_num(item.get("salary_max")),
            url=item.get("redirect_url", ""),
            description=strip_html(item.get("description")),
            posted_date=_iso_date(item.get("created")),
        )


def _num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _iso_date(value):
    """Adzuna 'created' is ISO-8601 already; keep just the date portion."""
    if not value:
        return None
    return str(value)[:10]
