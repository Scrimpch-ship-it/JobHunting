"""SQLite storage for the job aggregator.

One table, ``jobs``. Identity within a single source is (source, external_id);
cross-source duplicates are detected with a normalised title+company+location
key so the same role posted to two boards collapses to one entry in the UI.

Nothing here knows about scoring or fetching - it just persists rows and
answers queries. Keep it that way.
"""

from __future__ import annotations

import os
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator, Optional

# ---------------------------------------------------------------------------
# Backend selection.
#
# Two interchangeable backends, chosen at runtime from the environment:
#   * Local SQLite (default) - a file on disk. Great for running on your own
#     machine.
#   * Turso / libSQL - a free hosted SQLite-compatible database. Used when
#     TURSO_DATABASE_URL is set, so the app can run somewhere with an ephemeral
#     filesystem (e.g. Streamlit Community Cloud) and still keep its data.
#
# The rest of the module is backend-agnostic: it only uses execute/commit and
# reads rows as dicts via the helpers below, which work on both drivers.
# ---------------------------------------------------------------------------

# Local SQLite location. Override with JOBS_DB (handy for tests or storing the
# DB outside the project folder). Ignored when Turso is configured.
DB_PATH = Path(os.getenv("JOBS_DB") or (Path(__file__).resolve().parent / "jobs.db"))

# When using Turso, an embedded replica is cached at this local path and synced
# with the remote primary. It's just a cache - the source of truth is Turso.
_REPLICA_PATH = Path(
    os.getenv("TURSO_REPLICA_PATH")
    or (Path(__file__).resolve().parent / "turso-replica.db")
)


def using_turso() -> bool:
    """True when a Turso/libSQL remote is configured via the environment."""
    return bool(os.getenv("TURSO_DATABASE_URL"))


def backend_name() -> str:
    return "turso" if using_turso() else "sqlite"

# Valid values for the jobs.status column.
STATUSES = ("new", "seen", "saved", "dismissed")


def _now() -> str:
    """UTC timestamp in ISO-8601, second precision, used for first/last seen."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# The job record passed between fetchers, the matcher and storage.
# ---------------------------------------------------------------------------
@dataclass
class Job:
    """A single job listing.

    Fetchers create these (score/status left at defaults); the matcher fills in
    ``score``; storage persists them. ``external_id`` must be stable for a
    given listing on a given source so re-fetches update rather than duplicate.
    """

    source: str
    external_id: str
    title: str
    company: str = ""
    location: str = ""
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    url: str = ""
    description: str = ""
    posted_date: Optional[str] = None  # ISO date string if known
    closing_date: Optional[str] = None  # application deadline, ISO, if known
    score: float = 0.0
    status: str = "new"
    # Populated automatically on write.
    dedupe_key: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if not self.dedupe_key:
            self.dedupe_key = make_dedupe_key(
                self.title, self.company, self.location
            )


# ---------------------------------------------------------------------------
# Deduplication key
# ---------------------------------------------------------------------------
_WS = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^a-z0-9 ]+")
# Company suffixes / filler that shouldn't affect matching.
_COMPANY_NOISE = re.compile(
    r"\b(ltd|limited|plc|llp|inc|the|council|nhs|trust|group)\b"
)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = _NON_ALNUM.sub(" ", text)
    return _WS.sub(" ", text).strip()


def make_dedupe_key(title: str, company: str, location: str) -> str:
    """Normalised identity used to collapse the same role across sources.

    Lower-cased, accent-stripped, punctuation-removed, with common company
    filler words dropped. Location is reduced to its first token (usually the
    town) so "Newcastle" and "Newcastle upon Tyne" still match.
    """
    t = _normalize(title)
    c = _COMPANY_NOISE.sub(" ", _normalize(company))
    c = _WS.sub(" ", c).strip()
    loc = _normalize(location).split(" ")
    loc_token = loc[0] if loc and loc[0] else ""
    return f"{t}|{c}|{loc_token}"


# ---------------------------------------------------------------------------
# Connection / schema
# ---------------------------------------------------------------------------
@contextmanager
def connect(db_path: Path | str = DB_PATH) -> Iterator:
    """Yield a DB connection for the active backend.

    On the way out it commits, and for Turso it also syncs the embedded replica
    so writes reach the remote primary. Rows come back as plain tuples on both
    drivers - read them with :func:`rows` / :func:`one`, never index by name.
    """
    turso_url = os.getenv("TURSO_DATABASE_URL")
    if turso_url:
        import libsql_experimental as libsql  # lazy: only needed for Turso

        conn = libsql.connect(
            str(_REPLICA_PATH),
            sync_url=turso_url,
            auth_token=os.getenv("TURSO_AUTH_TOKEN", ""),
        )
        _safe_sync(conn)  # pull latest before anyone reads
        is_turso = True
    else:
        conn = sqlite3.connect(str(db_path))
        is_turso = False

    try:
        yield conn
        conn.commit()
        if is_turso:
            _safe_sync(conn)  # push/refresh after writes
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - close is best-effort
            pass


def _safe_sync(conn) -> None:
    try:
        conn.sync()
    except Exception:  # noqa: BLE001 - sync failures shouldn't crash a request
        pass


def rows(cur) -> list[dict]:
    """Materialise a cursor's results as a list of dicts (driver-agnostic)."""
    if cur.description is None:
        return []
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def one(cur) -> Optional[dict]:
    """Return the first row as a dict, or None."""
    if cur.description is None:
        return None
    cols = [d[0] for d in cur.description]
    row = cur.fetchone()
    return dict(zip(cols, row)) if row is not None else None


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source       TEXT    NOT NULL,
    external_id  TEXT    NOT NULL,
    title        TEXT    NOT NULL,
    company      TEXT    DEFAULT '',
    location     TEXT    DEFAULT '',
    salary_min   REAL,
    salary_max   REAL,
    url          TEXT    DEFAULT '',
    description  TEXT    DEFAULT '',
    posted_date  TEXT,
    closing_date TEXT,
    first_seen   TEXT    NOT NULL,
    last_seen    TEXT    NOT NULL,
    score        REAL    DEFAULT 0,
    status       TEXT    DEFAULT 'new',
    dedupe_key   TEXT    NOT NULL DEFAULT '',
    UNIQUE (source, external_id)
);
CREATE INDEX IF NOT EXISTS idx_jobs_dedupe   ON jobs (dedupe_key);
CREATE INDEX IF NOT EXISTS idx_jobs_status   ON jobs (status);
CREATE INDEX IF NOT EXISTS idx_jobs_score    ON jobs (score);
CREATE INDEX IF NOT EXISTS idx_jobs_lastseen ON jobs (last_seen);

-- Bookkeeping so the digest knows what "new since last run" means.
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def init_db(db_path: Path | str = DB_PATH) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def _migrate(conn) -> None:
    """Additive schema migrations for databases created by older versions.

    Uses positional access on PRAGMA rows (column name is index 1) so it works
    on both the sqlite3 and libSQL drivers.
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "closing_date" not in existing:
        conn.execute("ALTER TABLE jobs ADD COLUMN closing_date TEXT")


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------
def upsert_job(conn: sqlite3.Connection, job: Job) -> tuple[int, bool]:
    """Insert a new job or refresh an existing one.

    Identity is (source, external_id). On a repeat sighting we update the
    mutable fields and bump ``last_seen`` but preserve ``first_seen`` and the
    user-set ``status``. Returns (row_id, is_new).
    """
    now = _now()
    row = one(conn.execute(
        "SELECT id FROM jobs WHERE source = ? AND external_id = ?",
        (job.source, job.external_id),
    ))

    if row is None:
        cur = conn.execute(
            """
            INSERT INTO jobs (
                source, external_id, title, company, location,
                salary_min, salary_max, url, description, posted_date,
                closing_date, first_seen, last_seen, score, status, dedupe_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job.source, job.external_id, job.title, job.company,
                job.location, job.salary_min, job.salary_max, job.url,
                job.description, job.posted_date, job.closing_date, now, now,
                job.score, job.status, job.dedupe_key,
            ),
        )
        return int(cur.lastrowid), True

    # Existing: refresh content, keep first_seen and status.
    conn.execute(
        """
        UPDATE jobs SET
            title = ?, company = ?, location = ?, salary_min = ?,
            salary_max = ?, url = ?, description = ?, posted_date = ?,
            closing_date = ?, last_seen = ?, dedupe_key = ?
        WHERE id = ?
        """,
        (
            job.title, job.company, job.location, job.salary_min,
            job.salary_max, job.url, job.description, job.posted_date,
            job.closing_date, now, job.dedupe_key, row["id"],
        ),
    )
    return int(row["id"]), False


def save_jobs(jobs: Iterable[Job], db_path: Path | str = DB_PATH) -> dict:
    """Persist a batch of jobs. Returns {'new': n, 'updated': m, 'total': t}."""
    new = updated = 0
    with connect(db_path) as conn:
        for job in jobs:
            _, is_new = upsert_job(conn, job)
            if is_new:
                new += 1
            else:
                updated += 1
    return {"new": new, "updated": updated, "total": new + updated}


def set_score(conn: sqlite3.Connection, job_id: int, score: float) -> None:
    conn.execute("UPDATE jobs SET score = ? WHERE id = ?", (score, job_id))


def update_status(
    job_id: int, status: str, db_path: Path | str = DB_PATH
) -> bool:
    """Set a job's status (new/seen/saved/dismissed). Returns True if updated."""
    if status not in STATUSES:
        raise ValueError(f"invalid status {status!r}; must be one of {STATUSES}")
    with connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE jobs SET status = ? WHERE id = ?", (status, job_id)
        )
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------
def get_all_jobs(db_path: Path | str = DB_PATH) -> list[dict]:
    """Every job row, newest sighting first (used by the matcher)."""
    with connect(db_path) as conn:
        return rows(conn.execute("SELECT * FROM jobs ORDER BY last_seen DESC"))


def query_jobs(
    *,
    status: Optional[str] = None,
    source: Optional[str] = None,
    search: Optional[str] = None,
    location: Optional[str] = None,
    min_score: Optional[float] = None,
    sort: str = "score",
    order: str = "desc",
    collapse_duplicates: bool = True,
    db_path: Path | str = DB_PATH,
) -> list[dict]:
    """Filtered/sorted job list for the dashboard.

    When ``collapse_duplicates`` is set, cross-source duplicates (same
    dedupe_key) are collapsed to a single representative row - the highest
    scoring one - and a ``duplicate_count`` field reports how many were merged.
    """
    sort_columns = {
        "score": "score",
        "date": "COALESCE(posted_date, first_seen)",
        # Soonest deadline first when ascending; jobs with no closing date sink.
        "closing": "COALESCE(closing_date, '9999-12-31')",
        "first_seen": "first_seen",
        "last_seen": "last_seen",
        "title": "title",
        "company": "company",
        "source": "source",
    }
    sort_sql = sort_columns.get(sort, "score")
    order_sql = "ASC" if str(order).lower() == "asc" else "DESC"

    where: list[str] = []
    params: list = []
    if status:
        where.append("status = ?")
        params.append(status)
    if source:
        where.append("source = ?")
        params.append(source)
    if location:
        where.append("LOWER(location) LIKE ?")
        params.append(f"%{location.lower()}%")
    if min_score is not None:
        where.append("score >= ?")
        params.append(min_score)
    if search:
        where.append(
            "(LOWER(title) LIKE ? OR LOWER(company) LIKE ? "
            "OR LOWER(location) LIKE ? OR LOWER(description) LIKE ?)"
        )
        like = f"%{search.lower()}%"
        params.extend([like, like, like, like])

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    sql = f"SELECT * FROM jobs {where_sql} ORDER BY {sort_sql} {order_sql}"

    with connect(db_path) as conn:
        result_rows = rows(conn.execute(sql, tuple(params)))

    if not collapse_duplicates:
        return result_rows

    # Collapse duplicates: keep the best-scoring row per dedupe_key, but only
    # among rows that survived the filters above (so filtering stays intuitive).
    best: dict[str, dict] = {}
    counts: dict[str, int] = {}
    for r in result_rows:
        key = r["dedupe_key"] or f"__id{r['id']}"
        counts[key] = counts.get(key, 0) + 1
        if key not in best or r["score"] > best[key]["score"]:
            best[key] = r
    result = []
    for key, r in best.items():
        r = dict(r)
        r["duplicate_count"] = counts[key] - 1
        result.append(r)
    # Re-sort the collapsed set the same way SQL would have.
    reverse = order_sql == "DESC"
    def key_fn(r):
        if sort == "score":
            return r["score"]
        if sort == "date":
            return r.get("posted_date") or r["first_seen"]
        if sort == "closing":
            return r.get("closing_date") or "9999-12-31"
        return r.get(sort, "")
    result.sort(key=key_fn, reverse=reverse)
    return result


def get_job(job_id: int, db_path: Path | str = DB_PATH) -> Optional[dict]:
    with connect(db_path) as conn:
        return one(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)))


def get_new_jobs_for_digest(
    since: Optional[str],
    min_score: float,
    limit: int,
    db_path: Path | str = DB_PATH,
) -> list[dict]:
    """Jobs first seen after ``since`` (ISO ts) scoring >= min_score.

    Duplicates are collapsed to the best-scoring representative.
    """
    params: list = [min_score]
    where = ["score >= ?", "status != 'dismissed'"]
    if since:
        where.append("first_seen > ?")
        params.append(since)
    sql = (
        f"SELECT * FROM jobs WHERE {' AND '.join(where)} "
        f"ORDER BY score DESC"
    )
    with connect(db_path) as conn:
        result_rows = rows(conn.execute(sql, tuple(params)))

    best: dict[str, dict] = {}
    for r in result_rows:
        key = r["dedupe_key"] or f"__id{r['id']}"
        if key not in best or r["score"] > best[key]["score"]:
            best[key] = r
    collapsed = sorted(best.values(), key=lambda r: r["score"], reverse=True)
    return collapsed[:limit]


def get_sources(db_path: Path | str = DB_PATH) -> list[str]:
    with connect(db_path) as conn:
        return [
            r["source"]
            for r in rows(conn.execute(
                "SELECT DISTINCT source FROM jobs ORDER BY source"
            ))
        ]


def counts_by_status(db_path: Path | str = DB_PATH) -> dict:
    with connect(db_path) as conn:
        return {
            r["status"]: r["n"]
            for r in rows(conn.execute(
                "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"
            ))
        }


# ---------------------------------------------------------------------------
# Meta (last-run bookkeeping for the digest)
# ---------------------------------------------------------------------------
def get_meta(key: str, default=None, db_path: Path | str = DB_PATH):
    with connect(db_path) as conn:
        row = one(conn.execute("SELECT value FROM meta WHERE key = ?", (key,)))
    return row["value"] if row else default


def set_meta(key: str, value: str, db_path: Path | str = DB_PATH) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def utcnow_iso() -> str:
    return _now()
