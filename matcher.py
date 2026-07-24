"""Score jobs against the criteria in config.yaml.

The score is a single number (roughly 0-100, clamped) combining:
  * include-keyword hits (title worth more than description),
  * grade/seniority term hits (weighted higher),
  * location match,
  * recency (decaying with a configurable half-life),
  * salary vs. the configured minimum,
  * a heavy penalty for exclude-keyword hits.

Weights live in config under ``scoring`` so tuning needs no code change.
``score_all`` reads every stored job, (re)scores it, and writes the score back.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Optional

import storage


def _weights(config: dict) -> dict:
    defaults = {
        "title_keyword_points": 12,
        "desc_keyword_points": 4,
        "grade_points": 15,
        "location_match_points": 20,
        "recency_max_points": 20,
        "recency_halflife_days": 14,
        "salary_meets_min_points": 15,
        "below_min_salary_penalty": 20,
        "exclude_penalty": 60,
    }
    defaults.update(config.get("scoring", {}) or {})
    return defaults


def _word_boundary_count(needle: str, haystack: str) -> int:
    """Count non-overlapping occurrences of ``needle`` as a whole token/phrase."""
    if not needle:
        return 0
    pattern = r"\b" + re.escape(needle.lower()) + r"\b"
    return len(re.findall(pattern, haystack))


def score_job(job: dict, config: dict, today: Optional[date] = None) -> float:
    """Return the score for a single job dict (as returned by storage)."""
    w = _weights(config)
    kw = config.get("keywords", {})
    title = (job.get("title") or "").lower()
    desc = (job.get("description") or "").lower()
    location = (job.get("location") or "").lower()
    blob = f"{title} {desc} {location}"

    score = 0.0

    # --- exclude keywords: strong negative signal ---------------------------
    exclude_hits = sum(
        _word_boundary_count(term, blob) for term in kw.get("exclude", []) or []
    )
    score -= exclude_hits * w["exclude_penalty"]

    # --- include keywords ---------------------------------------------------
    for term in kw.get("include", []) or []:
        score += _word_boundary_count(term, title) * w["title_keyword_points"]
        score += _word_boundary_count(term, desc) * w["desc_keyword_points"]

    # --- grade / seniority terms (title or description) ---------------------
    for term in kw.get("grades", []) or []:
        hits = _word_boundary_count(term, f"{title} {desc}")
        score += hits * w["grade_points"]

    # --- location match -----------------------------------------------------
    match_terms = config.get("locations", {}).get("match_terms", []) or []
    if any(t.lower() in blob for t in match_terms):
        score += w["location_match_points"]

    # --- recency ------------------------------------------------------------
    score += _recency_points(job, w, today)

    # --- salary -------------------------------------------------------------
    score += _salary_points(job, config, w)

    # Clamp to a sane range; negatives collapse to 0.
    return round(max(0.0, min(score, 100.0)), 1)


def _recency_points(job: dict, w: dict, today: Optional[date]) -> float:
    posted = job.get("posted_date") or job.get("first_seen")
    d = _parse_date(posted)
    if not d:
        return 0.0
    today = today or date.today()
    age_days = max(0, (today - d).days)
    halflife = max(1, int(w["recency_halflife_days"]))
    factor = 0.5 ** (age_days / halflife)
    return w["recency_max_points"] * factor


def _salary_points(job: dict, config: dict, w: dict) -> float:
    minimum = config.get("salary", {}).get("minimum")
    unknown_ok = config.get("salary", {}).get("unknown_is_ok", True)
    if not minimum:
        return 0.0
    smin = job.get("salary_min")
    smax = job.get("salary_max")
    known = smin is not None or smax is not None
    if not known:
        return 0.0 if unknown_ok else -w["below_min_salary_penalty"] / 2
    best = max(v for v in (smin, smax) if v is not None)
    if best >= minimum:
        return w["salary_meets_min_points"]
    return -w["below_min_salary_penalty"]


def _parse_date(value) -> Optional[date]:
    if not value:
        return None
    text = str(value)
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(text[: len(fmt) + 6], fmt).date()
        except ValueError:
            continue
    # Last resort: ISO parse of the date prefix.
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def score_all(config: dict, db_path=storage.DB_PATH) -> int:
    """Re-score every stored job and persist. Returns the number scored."""
    jobs = storage.get_all_jobs(db_path)
    today = date.today()
    n = 0
    with storage.connect(db_path) as conn:
        for job in jobs:
            s = score_job(job, config, today)
            storage.set_score(conn, job["id"], s)
            n += 1
    return n
