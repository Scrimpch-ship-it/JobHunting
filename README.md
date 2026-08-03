# Job Aggregator

A personal, local job-hunting tool. It pulls listings from several sources,
scores them against your criteria, deduplicates across sources, and lets you
review everything in a local web dashboard plus a daily email/HTML digest.

Built for a **North East England** public-sector-flavoured search (project
support / programme / PMO roles around Newcastle, Gateshead, Durham and the
Tees Valley) but every bit of that lives in `config.yaml`, so retarget it by
editing config — no code changes.

Runs entirely on your own machine. Nothing is deployed, nothing is shared, the
database is a single local SQLite file.

---

## What it does

```
        Reed API ─┐
      Adzuna API ─┤
   North East Jobs ┤─►  fetch  ─►  dedupe + store (SQLite)  ─►  score  ─►  ┬─► Flask dashboard
  Durham Council ─┤        (one module per source)          (matcher.py)  └─► daily digest (email/HTML)
Tees Valley CA ──┘
```

- **Multiple sources, isolated.** Each source is its own module under
  `fetchers/`. If one errors or a website changes its markup, the others keep
  working — the failing source just logs a warning and returns nothing.
- **Scoring.** `matcher.py` scores each job on keyword matches (title weighted
  above description), grade/seniority terms (HEO/SEO/PMO…), location match,
  recency, and salary versus your minimum. Exclude-keywords tank the score.
- **Dedupe.** The same role posted to two boards collapses to one entry, matched
  on a normalised title + company + location key.
- **Review.** A clean local dashboard to filter/sort/search and mark jobs
  **saved** or **dismissed**.
- **Digest.** A daily HTML summary of new, high-scoring jobs — emailed if you've
  configured SMTP, otherwise saved as `digest.html`.

**Deliberately not included:** direct scraping of Indeed or LinkedIn (against
their Terms of Service — see [Indeed/LinkedIn](#indeed--linkedin-stretch-goal)),
and any Notion sync. This version is standalone SQLite + Flask only.

---

## Project layout

```
JobHunting/
├── fetchers/
│   ├── base.py          # shared BaseFetcher interface + helpers
│   ├── reed.py          # Reed API
│   ├── adzuna.py        # Adzuna API
│   ├── regional.py      # RSS-first / polite-scrape base + registry
│   ├── nejobs.py        # North East Jobs
│   ├── durham.py        # Durham County Council
│   ├── tees_valley.py   # Tees Valley Combined Authority
│   └── email_ingest.py  # documented stretch-goal stub (IMAP; not built)
├── storage.py           # SQLite schema, upserts, dedupe, queries
├── matcher.py           # scoring against config.yaml
├── app.py               # local Flask dashboard
├── streamlit_app.py     # hosted Streamlit dashboard (Streamlit Cloud)
├── digest.py            # HTML digest + optional SMTP email
├── run.py               # pipeline entry point (--once / --schedule / …)
├── config.yaml          # your search criteria + scoring weights
├── .env.example         # template for API keys / SMTP / Turso creds
├── requirements.txt
├── templates/index.html # Flask dashboard UI (plain HTML/CSS/vanilla JS)
└── .github/workflows/
    └── daily.yml        # scheduled daily fetch + digest (GitHub Actions)
```

There are two dashboards over the same data: **`app.py`** (Flask, for running
locally) and **`streamlit_app.py`** (Streamlit, for free hosting). Use whichever
suits you — they share the exact same back end.

---

## Setup

### 1. Install Python dependencies

Python 3.9+ is fine (developed on 3.11). A virtual environment is recommended:

```bash
cd JobHunting
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install --upgrade pip wheel
pip install -r requirements.txt
```

`requirements.txt` is the lean, local set (SQLite + Flask) and installs without
a compiler on any platform. The hosting extras (Streamlit + Turso) live in
`requirements-hosting.txt` and are **not** needed to run locally — don't install
them on your own machine unless you're hosting (`libsql-experimental` has no
prebuilt wheel on some setups, e.g. macOS + Python 3.9, and would try to
compile from Rust source).

> **If `feedparser`/`sgmllib3k` errors while building**, make sure `wheel` is
> installed (the line above does this). On some Linux systems you may also need:
> ```bash
> SETUPTOOLS_USE_DISTUTILS=stdlib pip install --no-build-isolation sgmllib3k
> pip install -r requirements.txt
> ```
> `feedparser` is only needed for the regional **RSS** feeds; the API sources
> and the dashboard work without it.

### 2. Register for the API keys (both free)

| Source | Register at | Put in `.env` as |
| --- | --- | --- |
| **Reed** | https://www.reed.co.uk/developers/jobseeker | `REED_API_KEY` |
| **Adzuna** | https://developer.adzuna.com/ | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` |

Both are optional individually — a source with no key is simply skipped, and
the rest of the app still runs.

### 3. Create your `.env`

```bash
cp .env.example .env
```

Then edit `.env` and paste in your keys. The `.env` file is git-ignored and
should never be committed. It also holds optional **SMTP** settings for
emailing the digest (see [Digest](#the-digest)).

### 4. Tune `config.yaml`

`config.yaml` is where you define what to search for and how jobs are scored:

- `search.query` / `extra_queries` — the searches sent to the APIs.
- `locations.targets` — locations queried against the APIs (North East towns).
- `locations.match_terms` — looser tokens that count as a location match when
  scoring.
- `salary.minimum` — annual GBP threshold.
- `keywords.include` / `keywords.grades` / `keywords.exclude` — scoring signals.
- `scoring.*` — the point weights, if you want to re-balance.
- `sources.*` — enable/disable sources and configure the regional ones.

Everything has sensible defaults; edit and re-run.

---

## Running

The pipeline is `fetch → dedupe/store → score → digest`, driven by `run.py`.

```bash
# One full pass, then exit. This is what you'll usually schedule.
python run.py --once

# Fetch + score, but skip the digest.
python run.py --fetch-only

# Rebuild/send the digest from data already in the DB.
python run.py --digest-only

# Run now, then keep running and repeat daily at 07:30 (blocks the terminal).
python run.py --schedule --at 07:30
```

For unattended daily runs, prefer a single `python run.py --once` invocation
driven by your OS scheduler (below) rather than leaving `--schedule` running.

### The dashboard

```bash
python app.py
# → open http://127.0.0.1:5000
```

Filter and sort by score, source, date, status; full-text search across title,
company, location and description; and use the **Save** / **Dismiss** buttons on
each card (these update the database instantly via a small JSON endpoint).
It binds to `127.0.0.1` only — it's a personal tool, not meant to be exposed.

---

## Scheduling a daily run

### Linux / macOS (cron)

Edit your crontab with `crontab -e` and add a line. Use absolute paths, and
point at the Python inside your virtualenv so dependencies are found:

```cron
# Run the aggregator every day at 07:30
30 7 * * * cd /full/path/to/JobHunting && /full/path/to/JobHunting/.venv/bin/python run.py --once >> /full/path/to/JobHunting/cron.log 2>&1
```

(If you're not using a venv, replace the python path with `/usr/bin/python3`.)
Check `cron.log` to confirm it's running.

### Windows (Task Scheduler)

1. Open **Task Scheduler** → **Create Basic Task…**
2. Name it e.g. "Job Aggregator", set the trigger to **Daily** at your chosen
   time.
3. Action: **Start a program**.
   - **Program/script:** the Python in your venv, e.g.
     `C:\path\to\JobHunting\.venv\Scripts\python.exe`
     (or just `python` if it's on your PATH).
   - **Add arguments:** `run.py --once`
   - **Start in:** `C:\path\to\JobHunting`
4. Finish. Right-click the task → **Run** once to test it.

---

## The digest

`digest.py` selects jobs first seen **since the last digest run** that score at
or above `digest.min_score`, best first, and renders a self-contained HTML
email.

- **With SMTP configured** (`SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD` in `.env`),
  it emails the digest to `DIGEST_TO` (defaults to your SMTP user).
- **Without SMTP**, it writes `digest.html` in the project folder and prints the
  path — open it in a browser.

For Gmail/Outlook use an **app-specific password**, not your main password. The
"since last run" marker only advances after a successful send, so a failed run
won't cause you to miss jobs.

---

## Regional sources (RSS-first, polite scraping)

The three regional sources (North East Jobs, Durham County Council, Tees Valley
Combined Authority) each:

1. **Use an RSS/Atom feed if one is configured.** If you find a feed URL for a
   source, paste it into that source's `rss_url` under
   `sources.regional.*` in `config.yaml` and it'll be used automatically —
   feeds are more reliable and polite than scraping.
2. **Fall back to a polite scrape** of the public search-results page if no feed
   is set. The scraper checks the site's `robots.txt` first, sends a real
   identifying `User-Agent`, and waits `request_delay_seconds` between requests.

Because council/portal HTML changes over time, the scrape parsers are written
defensively and will log a warning if they can't confidently find jobs — that's
your cue to either add an `rss_url` or tweak the `scrape_jobs()` selectors in
that source's module (`fetchers/nejobs.py`, `fetchers/durham.py`,
`fetchers/tees_valley.py`).

### Adding a new regional source later

The structure is built for this:

1. Copy one of the regional modules and subclass `RegionalFetcher`.
2. Give it a unique `name` and a `config_key` matching a new block under
   `sources.regional` in `config.yaml`.
3. Implement `scrape_jobs(soup, base_url)` for the scrape fallback.
4. Register the class in `REGIONAL_FETCHERS` / `build_regional_fetchers()` at
   the bottom of `fetchers/regional.py`.

---

## Indeed / LinkedIn (stretch goal)

This tool does **not** scrape Indeed or LinkedIn — both prohibit it in their
Terms of Service. The compliant approach, reserved for a future version, is to
create job-alert emails on those sites and have the app read those alert emails
from your own mailbox over IMAP. The interface and plan are documented in
`fetchers/email_ingest.py` (with `IMAP_*` placeholders already in
`.env.example`), but it is intentionally not implemented in v1.

---

## Hosting it for free (Streamlit Cloud + Turso)

You don't have to run this on your own machine. The free, private setup is:

- **Streamlit Community Cloud** hosts the dashboard (`streamlit_app.py`) — it
  runs real Python, so the fetchers work, and you can mark it **private** so
  only your own login can see it.
- **Turso** ([turso.tech](https://turso.tech)) provides a free, SQLite-compatible
  cloud database, so your data survives Streamlit's ephemeral filesystem.
- **GitHub Actions** (`.github/workflows/daily.yml`) runs the daily fetch +
  digest for free, writing to the same Turso database.

The storage backend switches automatically: set `TURSO_DATABASE_URL` (and
`TURSO_AUTH_TOKEN`) and the app uses Turso; leave them unset and it uses a local
`jobs.db`. Same code either way.

### 1. Create a Turso database

Sign up at [turso.tech](https://turso.tech) (free tier), then either in their web
dashboard or with their CLI:

```bash
turso db create jobhunting
turso db show jobhunting --url          # -> libsql://... (TURSO_DATABASE_URL)
turso db tokens create jobhunting       # -> the auth token (TURSO_AUTH_TOKEN)
```

The `jobs`/`meta` tables are created automatically on first run.

### 2. Deploy the dashboard to Streamlit Cloud

1. Push this repo to GitHub (already done if you're reading this there).
2. At [share.streamlit.io](https://share.streamlit.io), **New app** → pick this
   repo/branch, set **Main file path** to `streamlit_app.py`. Under **Advanced
   settings → Python dependencies file**, choose **`requirements-hosting.txt`**
   (it adds the Streamlit + Turso packages on top of the core set; those build
   cleanly on Streamlit Cloud's Linux). If your Streamlit Cloud only reads
   `requirements.txt`, add the two lines from `requirements-hosting.txt`
   (`streamlit`, `libsql-experimental`) to it instead.
3. In **Advanced settings → Secrets**, paste TOML (this is where your keys live —
   never in the code):
   ```toml
   TURSO_DATABASE_URL = "libsql://your-db.turso.io"
   TURSO_AUTH_TOKEN   = "your-token"
   REED_API_KEY       = "your-reed-key"
   ADZUNA_APP_ID      = "your-adzuna-id"
   ADZUNA_APP_KEY     = "your-adzuna-key"
   # optional, for the digest email:
   SMTP_HOST = "smtp.gmail.com"
   SMTP_USER = "you@gmail.com"
   SMTP_PASSWORD = "app-password"
   DIGEST_TO = "you@gmail.com"
   ```
4. Deploy. Use the app's **Fetch new jobs now** button to pull listings, then
   filter and Save/Dismiss as usual.
5. **Make it private:** in the app's settings, restrict viewers to your own
   email so it isn't publicly accessible (the dashboard has no login of its own).

### 3. Schedule the daily fetch + digest (GitHub Actions)

`.github/workflows/daily.yml` runs `python run.py --once` every morning. Add the
same values as **repository secrets** (Settings → Secrets and variables →
Actions): `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `REED_API_KEY`,
`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, and the `SMTP_*` / `DIGEST_TO` set if you want
the email. With SMTP configured you get the digest in your inbox; without it,
the digest is uploaded as a workflow artifact. You can also trigger it manually
from the **Actions** tab. Because data lives in Turso, nothing is committed back
to the repo.

> Tip: you can run the hosted stack and your local machine against the *same*
> Turso DB — just put the `TURSO_*` values in your local `.env` too.

---

## Data model

A single SQLite table, `jobs`:

| column | notes |
| --- | --- |
| `id` | primary key |
| `source`, `external_id` | unique together; identity within a source |
| `title`, `company`, `location` | |
| `salary_min`, `salary_max` | either may be null |
| `url`, `description`, `posted_date` | |
| `first_seen`, `last_seen` | set automatically on insert/update |
| `score` | 0–100, written by the matcher |
| `status` | `new` / `seen` / `saved` / `dismissed` |
| `dedupe_key` | normalised title+company+location, for cross-source dedupe |

The DB file defaults to `jobs.db` in the project folder; override with the
`JOBS_DB` environment variable if you want it elsewhere. It's git-ignored. Set
`TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN` instead to use a hosted Turso database
(see [Hosting](#hosting-it-for-free-streamlit-cloud--turso)) — the schema and
queries are identical on both backends.
```
