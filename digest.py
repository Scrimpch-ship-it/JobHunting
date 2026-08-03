"""Generate (and optionally email) a digest of new / high-scoring jobs.

Behaviour:
  * Selects jobs first seen since the last digest run, scoring >= the
    configured minimum, best first, deduped across sources.
  * Renders a clean, self-contained HTML email.
  * If SMTP_* credentials are present in the environment, emails it.
  * Otherwise writes digest.html next to this file and prints the path.

The "since last run" marker is stored in the DB (meta table) and only advanced
on a successful digest, so nothing is missed if a run fails.
"""

from __future__ import annotations

import os
import smtplib
import ssl
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape
from pathlib import Path
from typing import Optional

import storage

DIGEST_PATH = Path(__file__).resolve().parent / "digest.html"
_LAST_RUN_KEY = "last_digest_at"


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------
def select_jobs(config: dict, db_path=storage.DB_PATH) -> list[dict]:
    dcfg = config.get("digest", {})
    min_score = float(dcfg.get("min_score", 40))
    max_jobs = int(dcfg.get("max_jobs", 40))
    since = storage.get_meta(_LAST_RUN_KEY, default=None, db_path=db_path)
    return storage.get_new_jobs_for_digest(since, min_score, max_jobs, db_path)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def render_html(jobs: list[dict], config: dict) -> str:
    generated = datetime.now().strftime("%A %d %B %Y, %H:%M")
    if jobs:
        intro = f"{len(jobs)} new job{'s' if len(jobs) != 1 else ''} matching your criteria"
    else:
        intro = "No new matching jobs since the last digest"

    rows = "\n".join(_render_job(j) for j in jobs)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Job Digest</title>
</head>
<body style="margin:0;padding:0;background:#f4f5f7;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#1a1a2e;">
  <div style="max-width:680px;margin:0 auto;padding:24px 16px;">
    <h1 style="font-size:20px;margin:0 0 4px;">Job Digest</h1>
    <p style="color:#6b7280;margin:0 0 20px;font-size:13px;">{escape(intro)} &middot; {escape(generated)}</p>
    {rows if jobs else _empty_state()}
    <p style="color:#9ca3af;font-size:11px;margin-top:28px;text-align:center;">
      Generated locally by your job aggregator. Open the dashboard for full filtering &amp; controls.
    </p>
  </div>
</body>
</html>"""


def _render_job(job: dict) -> str:
    title = escape(job.get("title") or "Untitled role")
    company = escape(job.get("company") or "")
    location = escape(job.get("location") or "")
    source = escape(job.get("source") or "")
    url = escape(job.get("url") or "#")
    score = job.get("score", 0)
    salary = _salary_text(job)
    posted = escape(str(job.get("posted_date") or job.get("first_seen") or "")[:10])
    closes = _closing_bit(job)
    dup = job.get("duplicate_count") or 0
    dup_badge = (
        f'<span style="color:#9ca3af;font-size:11px;">&middot; also on {dup} other source{"s" if dup != 1 else ""}</span>'
        if dup
        else ""
    )
    meta_bits = " &middot; ".join(
        b for b in [company, location, salary, f"posted {posted}" if posted else "", closes] if b
    )
    return f"""
    <div style="background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:14px 16px;margin-bottom:12px;">
      <div style="display:flex;justify-content:space-between;align-items:baseline;">
        <a href="{url}" style="font-size:15px;font-weight:600;color:#1d4ed8;text-decoration:none;">{title}</a>
        <span style="background:{_score_colour(score)};color:#fff;font-size:12px;font-weight:600;border-radius:12px;padding:2px 9px;white-space:nowrap;">{score:g}</span>
      </div>
      <div style="color:#4b5563;font-size:13px;margin-top:5px;">{meta_bits}</div>
      <div style="color:#9ca3af;font-size:11px;margin-top:6px;">via {source} {dup_badge}</div>
    </div>"""


def _closing_bit(job: dict) -> str:
    """Closing-date fragment for the digest, flagging deadlines within 7 days."""
    from datetime import date

    cd = job.get("closing_date")
    if not cd:
        return ""
    text = str(cd)[:10]
    try:
        days_left = (date.fromisoformat(text) - date.today()).days
    except ValueError:
        return f"closes {escape(text)}"
    if days_left < 0:
        return ""  # already closed - don't clutter the digest
    if days_left <= 7:
        return (
            f'<span style="color:#b91c1c;font-weight:600;">closes {escape(text)} '
            f'({days_left}d left)</span>'
        )
    return f"closes {escape(text)} ({days_left}d)"


def _empty_state() -> str:
    return (
        '<div style="background:#fff;border:1px dashed #d1d5db;border-radius:10px;'
        'padding:28px;text-align:center;color:#6b7280;font-size:14px;">'
        "Nothing new this time. Check back after the next run.</div>"
    )


def _salary_text(job: dict) -> str:
    lo, hi = job.get("salary_min"), job.get("salary_max")
    if lo and hi and lo != hi:
        return f"£{lo:,.0f}–£{hi:,.0f}"
    if lo or hi:
        return f"£{(lo or hi):,.0f}"
    return ""


def _score_colour(score) -> str:
    try:
        s = float(score)
    except (TypeError, ValueError):
        s = 0
    if s >= 70:
        return "#16a34a"
    if s >= 45:
        return "#ca8a04"
    return "#6b7280"


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------
def _smtp_config() -> Optional[dict]:
    host = os.getenv("SMTP_HOST")
    user = os.getenv("SMTP_USER")
    password = os.getenv("SMTP_PASSWORD")
    if not (host and user and password):
        return None
    return {
        "host": host,
        "port": int(os.getenv("SMTP_PORT", "587")),
        "user": user,
        "password": password,
        "use_tls": os.getenv("SMTP_USE_TLS", "true").lower() != "false",
        "to": os.getenv("DIGEST_TO") or user,
        "from": os.getenv("DIGEST_FROM") or user,
    }


def _send_email(html: str, subject: str, cfg: dict) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = cfg["from"]
    msg["To"] = cfg["to"]
    msg.attach(MIMEText("Open this digest in an HTML-capable client.", "plain"))
    msg.attach(MIMEText(html, "html"))

    if cfg["use_tls"]:
        context = ssl.create_default_context()
        with smtplib.SMTP(cfg["host"], cfg["port"], timeout=30) as server:
            server.starttls(context=context)
            server.login(cfg["user"], cfg["password"])
            server.sendmail(cfg["from"], [cfg["to"]], msg.as_string())
    else:
        with smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=30) as server:
            server.login(cfg["user"], cfg["password"])
            server.sendmail(cfg["from"], [cfg["to"]], msg.as_string())


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def generate_digest(config: dict, db_path=storage.DB_PATH) -> dict:
    """Build and deliver the digest.

    Returns a dict describing what happened: keys ``count``, ``delivery``
    ('email' or 'file'), and ``path`` (for file delivery).
    """
    jobs = select_jobs(config, db_path)
    prefix = config.get("digest", {}).get("subject_prefix", "[Job Digest]")
    subject = f"{prefix} {len(jobs)} new job(s) - {datetime.now():%d %b %Y}"
    html = render_html(jobs, config)

    result = {"count": len(jobs), "delivery": None, "path": None}
    smtp = _smtp_config()
    if smtp:
        _send_email(html, subject, smtp)
        result["delivery"] = "email"
        print(f"Digest emailed to {smtp['to']} ({len(jobs)} job(s)).")
    else:
        DIGEST_PATH.write_text(html, encoding="utf-8")
        result["delivery"] = "file"
        result["path"] = str(DIGEST_PATH)
        print(
            f"No SMTP credentials found - digest written to {DIGEST_PATH} "
            f"({len(jobs)} job(s)). Open it in a browser."
        )

    # Advance the "since" marker only after a successful delivery.
    storage.set_meta(_LAST_RUN_KEY, storage.utcnow_iso(), db_path=db_path)
    return result


if __name__ == "__main__":
    # Allow standalone: `python digest.py` regenerates from existing DB data.
    import yaml
    from dotenv import load_dotenv

    load_dotenv()
    cfg_path = Path(__file__).resolve().parent / "config.yaml"
    with open(cfg_path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    storage.init_db()
    generate_digest(cfg)
