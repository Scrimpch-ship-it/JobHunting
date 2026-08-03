"""Local Flask dashboard for reviewing aggregated jobs.

Run:
    python app.py            # serves http://127.0.0.1:5000

Bind is 127.0.0.1 only - this is a personal tool, not meant to be exposed.
No build step: the UI is one server-rendered template plus a little vanilla JS
for the status buttons (which hit small JSON endpoints).
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import yaml
from flask import Flask, jsonify, render_template, request

import storage

app = Flask(__name__)
CONFIG_PATH = Path(__file__).resolve().parent / "config.yaml"


def _load_config() -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except FileNotFoundError:
        return {}


def _location_options(config: dict) -> list[dict]:
    """Curated location choices for the filter dropdown: the configured target
    towns (reduced to a search token) plus Remote/Hybrid."""
    opts: list[dict] = []
    seen: set[str] = set()
    for target in config.get("locations", {}).get("targets", []) or []:
        token = re.split(r"[ ,\-]", target)[0].lower()
        if token and token not in seen:
            seen.add(token)
            opts.append({"label": target, "value": token})
    for extra in ("Remote", "Hybrid"):
        if extra.lower() not in seen:
            seen.add(extra.lower())
            opts.append({"label": extra, "value": extra.lower()})
    return opts


def _annotate_closing(jobs: list[dict]) -> list[dict]:
    """Add days_left / closing_soon to each job from its closing_date."""
    today = date.today()
    for j in jobs:
        j["days_left"] = None
        j["closing_soon"] = False
        cd = j.get("closing_date")
        if cd:
            try:
                dl = (date.fromisoformat(str(cd)[:10]) - today).days
                j["days_left"] = dl
                j["closing_soon"] = 0 <= dl <= 7
            except ValueError:
                pass
    return jobs


@app.route("/")
def index():
    storage.init_db()  # harmless if already created; avoids a cryptic error
    status = request.args.get("status") or None
    source = request.args.get("source") or None
    search = request.args.get("q") or None
    location = request.args.get("location") or None
    sort = request.args.get("sort", "score")
    order = request.args.get("order", "desc")
    min_score = request.args.get("min_score", type=float)

    jobs = storage.query_jobs(
        status=status,
        source=source,
        search=search,
        location=location,
        sort=sort,
        order=order,
        min_score=min_score,
    )
    _annotate_closing(jobs)
    return render_template(
        "index.html",
        jobs=jobs,
        sources=storage.get_sources(),
        locations=_location_options(_load_config()),
        counts=storage.counts_by_status(),
        statuses=storage.STATUSES,
        current={
            "status": status or "",
            "source": source or "",
            "q": search or "",
            "location": location or "",
            "sort": sort,
            "order": order,
            "min_score": "" if min_score is None else min_score,
        },
        total=len(jobs),
    )


@app.route("/api/jobs/<int:job_id>/status", methods=["POST"])
def set_status(job_id: int):
    """Mark a job saved / dismissed / seen / new. Used by the dashboard buttons."""
    data = request.get_json(silent=True) or {}
    new_status = data.get("status")
    if new_status not in storage.STATUSES:
        return jsonify({"ok": False, "error": "invalid status"}), 400
    updated = storage.update_status(job_id, new_status)
    if not updated:
        return jsonify({"ok": False, "error": "job not found"}), 404
    return jsonify({"ok": True, "id": job_id, "status": new_status})


@app.route("/api/jobs/<int:job_id>")
def job_detail(job_id: int):
    job = storage.get_job(job_id)
    if not job:
        return jsonify({"ok": False, "error": "not found"}), 404
    return jsonify({"ok": True, "job": job})


if __name__ == "__main__":
    storage.init_db()
    app.run(host="127.0.0.1", port=5000, debug=True)
