"""
Startup Job Finder — Screening Dashboard

Browse, filter, and track startup internship opportunities.
Keyboard-driven: arrow keys to navigate, shortcuts to act.

Usage:
    python3 app.py                    # Start on port 5050
    python3 app.py --port 5055        # Custom port
"""

import os
import sys
import json
import sqlite3
import glob
import secrets
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory
import threading

from google_sheets_sync import is_configured as sheets_sync_configured
from google_sheets_sync import sync_job

app = Flask(__name__, static_folder="static")

DB_PATH = os.path.join(os.path.dirname(__file__), "jobs.db")


@app.before_request
def protect_mutating_api_routes():
    """Require a shared token for every state-changing API request."""
    if not request.path.startswith("/api/") or request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    expected = os.environ.get("APP_API_TOKEN")
    if not expected:
        return jsonify({"error": "APP_API_TOKEN is not configured"}), 503
    provided = request.headers.get("X-App-Token", "")
    if not secrets.compare_digest(provided, expected):
        return jsonify({"error": "Authentication required"}), 401
    return None


def get_db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init_db():
    con = get_db()
    con.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT UNIQUE NOT NULL,
            title TEXT,
            summary TEXT,
            category TEXT,
            query TEXT,
            score REAL,
            source_domain TEXT,
            published_date TEXT,
            favicon TEXT,
            status TEXT DEFAULT 'new',
            notes TEXT DEFAULT '',
            company TEXT DEFAULT '',
            location TEXT DEFAULT '',
            source TEXT DEFAULT 'exa',
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
        CREATE INDEX IF NOT EXISTS idx_jobs_category ON jobs(category);

        CREATE TABLE IF NOT EXISTS scan_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT UNIQUE NOT NULL,
            title TEXT,
            company TEXT,
            portal TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );
    """)

    # Migrate existing tables: add columns if missing
    existing = {row[1] for row in con.execute("PRAGMA table_info(jobs)").fetchall()}
    migrations = [
        ("company", "TEXT DEFAULT ''"),
        ("location", "TEXT DEFAULT ''"),
        ("source", "TEXT DEFAULT 'exa'"),
    ]
    for col, typedef in migrations:
        if col not in existing:
            con.execute(f"ALTER TABLE jobs ADD COLUMN {col} {typedef}")

    con.commit()
    con.close()


BLACKLISTED_DOMAINS = [
    "internsg.com",
]

# Jobs must match at least one of these location keywords (case-insensitive).
# Jobs with empty/unknown location are kept (mostly Exa results without location data).
ALLOWED_LOCATIONS = [
    "united states", "usa", "us", "remote",
    "san francisco", "new york", "nyc", "seattle", "boston", "chicago",
    "austin", "washington", "palo alto", "nashville", "honolulu",
    "sf", "ca", "ny",
    "amer", "namer", "north america",
    "canada", "toronto", "ottawa", "montreal", "ontario", "vancouver",
]


def is_allowed_location(location):
    if not location:
        return True
    loc = location.lower()
    return any(kw in loc for kw in ALLOWED_LOCATIONS)

STALE_PATTERNS = [
    "no longer accepting",
    "deadline has passed",
    "application deadline was",
    "applications closed",
    "position has been filled",
    "role is no longer",
    "no longer available",
    "posting has expired",
    "this job has expired",
    "no longer open",
    "this position is closed",
    "this role is closed",
]


def is_stale_summary(summary):
    if not summary:
        return False
    s = summary.lower()
    return any(p in s for p in STALE_PATTERNS)


def is_blacklisted_url(url):
    if not url:
        return False
    return any(d in url for d in BLACKLISTED_DOMAINS)


def cleanup_stale_jobs():
    """Mark jobs with stale summary text as rejected. Returns count updated."""
    con = get_db()
    where = " OR ".join([f"LOWER(summary) LIKE ?" for _ in STALE_PATTERNS])
    params = [f"%{p}%" for p in STALE_PATTERNS]
    cursor = con.execute(
        f"UPDATE jobs SET status = 'rejected', "
        f"notes = COALESCE(notes,'') || ' [auto: stale posting]', "
        f"updated_at = datetime('now') "
        f"WHERE status = 'new' AND ({where})",
        params,
    )
    n = cursor.rowcount

    # Delete blacklisted domain jobs entirely
    for domain in BLACKLISTED_DOMAINS:
        con.execute("DELETE FROM jobs WHERE url LIKE ?", (f"%{domain}%",))

    # Delete jobs with non-NA locations
    rows = con.execute("SELECT id, location FROM jobs WHERE location != ''").fetchall()
    for row in rows:
        if not is_allowed_location(row[1]):
            con.execute("DELETE FROM jobs WHERE id = ?", (row[0],))

    con.commit()
    con.close()
    return n


def load_latest_json():
    """Find and load the most recent startup_jobs JSON file."""
    files = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "startup_jobs_*.json")))
    if not files:
        return []
    with open(files[-1]) as f:
        return json.load(f)


def import_jobs():
    """Import jobs from JSON into SQLite if not already present."""
    jobs = load_latest_json()
    if not jobs:
        return 0
    con = get_db()
    imported = 0
    for j in jobs:
        url = j.get("url", "").rstrip("/")
        if not url or is_blacklisted_url(url):
            continue
        try:
            domain = url.split("/")[2]
        except IndexError:
            domain = ""
        try:
            con.execute(
                """INSERT OR IGNORE INTO jobs (url, title, summary, category, query, score, source_domain, published_date, favicon)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    url,
                    j.get("title", ""),
                    j.get("summary", ""),
                    j.get("_category", ""),
                    j.get("_query", ""),
                    j.get("score", 0),
                    domain,
                    j.get("publishedDate", ""),
                    j.get("favicon", ""),
                ),
            )
            imported += con.total_changes
        except Exception:
            pass
    con.commit()
    con.close()
    cleanup_stale_jobs()
    return imported


# ── Routes ──


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/api/jobs")
def api_jobs():
    status = request.args.get("status", "new")
    category = request.args.get("category", "")
    search = request.args.get("search", "")
    sort = request.args.get("sort", "score")
    source = request.args.get("source", "")
    limit = request.args.get("limit", 200, type=int)
    offset = request.args.get("offset", 0, type=int)

    con = get_db()
    clauses = []
    params = []

    if status and status != "all":
        clauses.append("status = ?")
        params.append(status)
    if category:
        clauses.append("category = ?")
        params.append(category)
    if source:
        clauses.append("source = ?")
        params.append(source)
    if search:
        clauses.append("(title LIKE ? OR summary LIKE ? OR source_domain LIKE ? OR company LIKE ?)")
        s = f"%{search}%"
        params.extend([s, s, s, s])

    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    order = {"score": "score DESC", "date": "published_date DESC", "title": "title ASC"}.get(sort, "score DESC")

    rows = con.execute(
        f"SELECT * FROM jobs {where} ORDER BY {order} LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()

    total = con.execute(f"SELECT COUNT(*) FROM jobs {where}", params).fetchone()[0]

    con.close()
    return jsonify({"jobs": [dict(r) for r in rows], "total": total})


@app.route("/api/jobs/<int:job_id>/status", methods=["POST"])
def api_update_status(job_id):
    data = request.get_json() or {}
    status = data.get("status")
    if status not in ("new", "interested", "applied", "saved", "rejected"):
        return jsonify({"error": "Invalid status"}), 400
    con = get_db()
    con.execute(
        "UPDATE jobs SET status = ?, updated_at = datetime('now') WHERE id = ?",
        (status, job_id),
    )
    con.commit()
    row = con.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    con.close()
    sync = {"synced": False, "reason": "job_not_found"}
    if row:
        try:
            sync = sync_job(dict(row))
        except Exception as exc:
            app.logger.exception("Google Sheets sync failed")
            sync = {"synced": False, "reason": str(exc)}
    return jsonify({"ok": True, "sheet_sync": sync})


@app.route("/api/jobs/<int:job_id>/notes", methods=["POST"])
def api_update_notes(job_id):
    data = request.get_json() or {}
    notes = data.get("notes", "")
    con = get_db()
    con.execute(
        "UPDATE jobs SET notes = ?, updated_at = datetime('now') WHERE id = ?",
        (notes, job_id),
    )
    con.commit()
    row = con.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    con.close()
    sync = {"synced": False, "reason": "job_not_found"}
    if row:
        try:
            sync = sync_job(dict(row))
        except Exception as exc:
            app.logger.exception("Google Sheets sync failed")
            sync = {"synced": False, "reason": str(exc)}
    return jsonify({"ok": True, "sheet_sync": sync})


@app.route("/api/sync/sheets", methods=["POST"])
def api_sync_sheets():
    """Backfill all tracked jobs to the configured Google Sheet."""
    if not sheets_sync_configured():
        return jsonify({"error": "Google Sheets sync is not configured"}), 503

    con = get_db()
    rows = con.execute(
        "SELECT * FROM jobs WHERE status IN ('interested', 'saved', 'applied', 'rejected') "
        "ORDER BY updated_at ASC"
    ).fetchall()
    con.close()

    synced = 0
    errors = []
    for row in rows:
        try:
            result = sync_job(dict(row))
            synced += int(result.get("synced", False))
        except Exception as exc:
            errors.append({"id": row["id"], "error": str(exc)})
    return jsonify({"synced": synced, "errors": errors, "total": len(rows)})


@app.route("/api/stats")
def api_stats():
    con = get_db()
    counts = {}
    for row in con.execute(
        "SELECT status, COUNT(*) as cnt FROM jobs GROUP BY status"
    ).fetchall():
        counts[row["status"]] = row["cnt"]

    categories = {}
    for row in con.execute(
        "SELECT category, COUNT(*) as cnt FROM jobs GROUP BY category ORDER BY cnt DESC"
    ).fetchall():
        categories[row["category"]] = row["cnt"]

    domains = {}
    for row in con.execute(
        "SELECT source_domain, COUNT(*) as cnt FROM jobs GROUP BY source_domain ORDER BY cnt DESC LIMIT 15"
    ).fetchall():
        domains[row["source_domain"]] = row["cnt"]

    sources = {}
    for row in con.execute(
        "SELECT COALESCE(source, 'exa') as src, COUNT(*) as cnt FROM jobs GROUP BY src ORDER BY cnt DESC"
    ).fetchall():
        sources[row["src"]] = row["cnt"]

    con.close()
    return jsonify({"counts": counts, "categories": categories, "domains": domains, "sources": sources})


@app.route("/api/reimport", methods=["POST"])
def api_reimport():
    n = import_jobs()
    return jsonify({"imported": n})


@app.route("/api/cleanup-stale", methods=["POST"])
def api_cleanup_stale():
    n = cleanup_stale_jobs()
    return jsonify({"rejected": n})


scan_status = {"running": False, "last_result": None}


@app.route("/api/scan", methods=["POST"])
def api_scan():
    if scan_status["running"]:
        return jsonify({"error": "Scan already in progress"}), 409

    try:
        from scanner import scan_portals
    except ImportError:
        return jsonify({"error": "scanner.py not found"}), 500

    def run_scan():
        scan_status["running"] = True
        try:
            result = scan_portals(DB_PATH)
            scan_status["last_result"] = result
        except Exception as e:
            scan_status["last_result"] = {"error": str(e), "new_jobs": 0}
        finally:
            scan_status["running"] = False

    thread = threading.Thread(target=run_scan, daemon=True)
    thread.start()
    return jsonify({"started": True})


@app.route("/api/scan/status")
def api_scan_status():
    return jsonify({
        "running": scan_status["running"],
        "last_result": scan_status["last_result"],
    })


init_db()

if __name__ == "__main__":
    n = import_jobs()
    print(f"Loaded {n} new jobs into database")

    port = 5050
    for i, arg in enumerate(sys.argv):
        if arg == "--port" and i + 1 < len(sys.argv):
            port = int(sys.argv[i + 1])

    app.run(host="0.0.0.0", port=port, debug=True)
