"""Streamlit dashboard - a hosted alternative to the local Flask app (app.py).

Designed to run for free on Streamlit Community Cloud with a Turso database, so
your data survives Streamlit's ephemeral filesystem. It reuses the exact same
back end (storage / matcher / fetchers / digest) as everything else.

Locally:
    streamlit run streamlit_app.py

On Streamlit Community Cloud:
    * Point it at this repo/branch with streamlit_app.py as the entry file.
    * Add your secrets (TURSO_*, REED_*, ADZUNA_*, optional SMTP_*) in the app's
      Settings -> Secrets (TOML). They're bridged into the environment below.
    * Set the app to "private" and share with your own email so it isn't public.

See the README's "Hosting" section for the full walkthrough.
"""

from __future__ import annotations

import os
import re
from datetime import date
from pathlib import Path

import streamlit as st
import yaml

# --- Bridge Streamlit secrets into the environment BEFORE importing the back
# end, so storage (Turso) and the fetchers (API keys) pick them up via os.getenv.
try:
    for _k, _v in dict(st.secrets).items():
        if isinstance(_v, (str, int, float, bool)):
            os.environ.setdefault(_k, str(_v))
except Exception:  # no secrets file locally - that's fine
    pass

import storage  # noqa: E402
import matcher  # noqa: E402
from fetchers import build_fetchers  # noqa: E402

CONFIG_PATH = Path(__file__).resolve().parent / "config.yaml"

st.set_page_config(page_title="Job Aggregator", page_icon="💼", layout="wide")


@st.cache_data
def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def salary_text(job: dict) -> str:
    lo, hi = job.get("salary_min"), job.get("salary_max")
    if lo and hi and lo != hi:
        return f"£{lo:,.0f}–£{hi:,.0f}"
    if lo or hi:
        return f"£{(lo or hi):,.0f}"
    return ""


def location_options(config: dict) -> list[dict]:
    """Curated location choices: configured targets (as tokens) + Remote/Hybrid."""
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


def closing_text(job: dict) -> str | None:
    """Human label for a job's closing date, flagging deadlines within 7 days."""
    cd = job.get("closing_date")
    if not cd:
        return None
    try:
        days_left = (date.fromisoformat(str(cd)[:10]) - date.today()).days
    except ValueError:
        return f"closes {str(cd)[:10]}"
    if days_left < 0:
        return f"closed {str(cd)[:10]}"
    if days_left <= 7:
        return f"⏳ closes {str(cd)[:10]} ({days_left}d left)"
    return f"closes {str(cd)[:10]} ({days_left}d)"


def score_colour(score) -> str:
    try:
        s = float(score)
    except (TypeError, ValueError):
        s = 0
    return "#16a34a" if s >= 70 else "#ca8a04" if s >= 45 else "#6b7280"


def run_fetch(config: dict) -> tuple[int, int, str]:
    """Fetch every source, store, re-score. Returns (fetched, scored, note)."""
    storage.init_db()
    fetchers = build_fetchers(config)
    if not fetchers:
        return 0, 0, "No sources active - add API keys in Secrets, or enable regional sources."
    all_jobs = []
    for f in fetchers:
        all_jobs.extend(f.safe_fetch())
    if all_jobs:
        storage.save_jobs(all_jobs)
    scored = matcher.score_all(config)
    return len(all_jobs), scored, ""


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
config = load_config()
storage.init_db()

st.title("💼 Job Aggregator")
st.caption(f"Storage backend: **{storage.backend_name()}**")

# --- Sidebar: fetch + filters ---------------------------------------------
with st.sidebar:
    st.header("Fetch")
    if st.button("🔄 Fetch new jobs now", use_container_width=True, type="primary"):
        with st.spinner("Fetching from all sources…"):
            try:
                fetched, scored, note = run_fetch(config)
                if note:
                    st.warning(note)
                else:
                    st.success(f"Fetched {fetched}, scored {scored}.")
            except Exception as exc:  # noqa: BLE001
                st.error(f"Fetch failed: {exc}")
        st.rerun()

    st.divider()
    st.header("Filters")
    search = st.text_input("Search", placeholder="title, company, keyword…")
    loc_choices = location_options(config)
    loc_labels = ["any", *[o["label"] for o in loc_choices]]
    loc_label = st.selectbox("Location", loc_labels)
    location = (
        None if loc_label == "any"
        else next(o["value"] for o in loc_choices if o["label"] == loc_label)
    )
    status = st.selectbox("Status", ["any", *storage.STATUSES])
    source_opts = ["any", *storage.get_sources()]
    source = st.selectbox("Source", source_opts)
    min_score = st.slider("Minimum score", 0, 100, 0, step=5)
    sort = st.selectbox(
        "Sort by", ["score", "date", "closing", "title", "company", "source"]
    )
    order = st.radio("Order", ["desc", "asc"], horizontal=True)

# --- Header metrics --------------------------------------------------------
counts = storage.counts_by_status()
cols = st.columns(len(storage.STATUSES))
for col, st_name in zip(cols, storage.STATUSES):
    col.metric(st_name.capitalize(), counts.get(st_name, 0))

# --- Query -----------------------------------------------------------------
jobs = storage.query_jobs(
    status=None if status == "any" else status,
    source=None if source == "any" else source,
    search=search or None,
    location=location,
    min_score=min_score or None,
    sort=sort,
    order=order,
)

st.write(f"**{len(jobs)}** job(s) shown · duplicates collapsed")

if not jobs:
    st.info("No jobs match these filters. Click **Fetch new jobs now** in the "
            "sidebar to pull some (make sure your API keys are set).")

# --- Job list --------------------------------------------------------------
for job in jobs:
    with st.container(border=True):
        left, right = st.columns([0.85, 0.15])
        with left:
            title = job.get("title") or "Untitled role"
            url = job.get("url") or "#"
            st.markdown(f"#### [{title}]({url})")
            sub_bits = [
                b for b in (
                    job.get("company") or "",
                    job.get("location") or "",
                    salary_text(job),
                ) if b
            ]
            st.markdown(
                f"<span style='color:#4b5563'>{' · '.join(sub_bits)}</span>",
                unsafe_allow_html=True,
            )
            tags = [f"via {job.get('source','')}", f"status: {job.get('status','')}"]
            if job.get("duplicate_count"):
                tags.append(f"+{job['duplicate_count']} dup")
            if job.get("posted_date"):
                tags.append(f"posted {str(job['posted_date'])[:10]}")
            closes = closing_text(job)
            if closes:
                tags.append(closes)
            st.caption(" · ".join(tags))
        with right:
            colour = score_colour(job.get("score"))
            st.markdown(
                f"<div style='text-align:center;background:{colour};color:#fff;"
                f"border-radius:12px;padding:6px 0;font-weight:700;font-size:20px'>"
                f"{job.get('score', 0):g}</div>",
                unsafe_allow_html=True,
            )

        if job.get("description"):
            with st.expander("Description"):
                st.write(job["description"][:2000])

        b1, b2, b3, _ = st.columns([0.16, 0.16, 0.16, 0.52])
        jid = job["id"]
        if b1.button("★ Save", key=f"save-{jid}"):
            storage.update_status(jid, "saved")
            st.rerun()
        if b2.button("✕ Dismiss", key=f"dismiss-{jid}"):
            storage.update_status(jid, "dismissed")
            st.rerun()
        if b3.button("Reset", key=f"reset-{jid}"):
            storage.update_status(jid, "seen")
            st.rerun()
