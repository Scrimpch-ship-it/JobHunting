"""Reed.co.uk jobseeker API fetcher.

Docs / free API key: https://www.reed.co.uk/developers/jobseeker

Auth is HTTP Basic: the API key is the username, the password is empty.
We issue one request per (query x location) combination so the North-East
locations each get proper coverage, then let the pipeline dedupe.
"""

from __future__ import annotations

from typing import List

from storage import Job
from .base import BaseFetcher, FetcherError, strip_html, clean, DEFAULT_TIMEOUT

REED_ENDPOINT = "https://www.reed.co.uk/api/1.0/search"


class ReedFetcher(BaseFetcher):
    name = "reed"

    def __init__(self, config: dict, api_key: str):
        super().__init__(config)
        self.api_key = api_key
        self.session.auth = (api_key, "")  # Basic auth, empty password
        self.results_per_query = int(
            config.get("sources", {}).get("reed", {}).get("results_per_query", 50)
        )
        self.distance = int(
            config.get("locations", {}).get("distance_miles", 10)
        )

    def fetch(self) -> List[Job]:
        jobs: dict[str, Job] = {}
        queries = self.queries() or [""]
        locations = self.locations() or [""]
        min_salary = self.minimum_salary()

        for query in queries:
            for location in locations:
                for job in self._search_one(query, location, min_salary):
                    jobs[job.external_id] = job  # de-dupe within Reed by id
        return list(jobs.values())

    def _search_one(self, query: str, location: str, min_salary) -> List[Job]:
        params = {
            "keywords": query,
            "resultsToTake": self.results_per_query,
        }
        if location:
            params["locationName"] = location
            params["distanceFromLocation"] = self.distance
        if min_salary:
            params["minimumSalary"] = min_salary

        resp = self.session.get(
            REED_ENDPOINT, params=params, timeout=DEFAULT_TIMEOUT
        )
        if resp.status_code == 401:
            raise FetcherError("Reed rejected the API key (401). Check REED_API_KEY.")
        resp.raise_for_status()
        payload = resp.json()

        out: List[Job] = []
        for item in payload.get("results", []):
            out.append(self._to_job(item))
        return out

    def _to_job(self, item: dict) -> Job:
        return Job(
            source=self.name,
            external_id=str(item.get("jobId")),
            title=clean(item.get("jobTitle")),
            company=clean(item.get("employerName")),
            location=clean(item.get("locationName")),
            salary_min=_num(item.get("minimumSalary")),
            salary_max=_num(item.get("maximumSalary")),
            url=item.get("jobUrl", ""),
            description=strip_html(item.get("jobDescription")),
            posted_date=_reed_date(item.get("date")),
            closing_date=_reed_date(item.get("expirationDate")),
        )


def _num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _reed_date(value):
    """Reed returns dates like '24/07/2026' -> normalise to ISO 'YYYY-MM-DD'."""
    if not value:
        return None
    try:
        d, m, y = value.split("/")
        return f"{y}-{int(m):02d}-{int(d):02d}"
    except (ValueError, AttributeError):
        return value
