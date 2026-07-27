"""One-way sync from the job finder database to the Google Sheets tracker."""

import json
import os
from datetime import datetime, timezone
from urllib.parse import urlsplit

SHEET_NAME = "Companies & Roles"
DATA_RANGE = f"'{SHEET_NAME}'!A4:O103"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

STATUS_MAP = {
    "interested": "Role Found",
    "saved": "Target",
    "applied": "Applied",
    "rejected": "Rejected",
}


def is_configured():
    return bool(
        os.environ.get("GOOGLE_SHEETS_SPREADSHEET_ID")
        and os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    )


def _service():
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build

    info = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
    # Vercel and other dashboards often store escaped newlines in JSON secrets.
    if "private_key" in info:
        info["private_key"] = info["private_key"].replace("\\n", "\n")
    credentials = Credentials.from_service_account_info(info, scopes=SCOPES)
    return build("sheets", "v4", credentials=credentials, cache_discovery=False)


def _industry(category, title, company):
    text = f"{category} {title} {company}".lower()
    if any(term in text for term in ("frontier ai", "artificial intelligence", "anthropic", "openai")):
        return "Frontier AI"
    if any(term in text for term in ("venture", "vc", "investor", "investment")):
        return "Venture Capital"
    if any(term in text for term in ("finance", "quant", "trading", "capital")):
        return "Investing / Finance"
    if any(term in text for term in ("software", "developer", "engineer", "technology")):
        return "Technology"
    return "Startup"


def _job_type(title):
    text = (title or "").lower()
    if "intern" in text:
        return "Internship"
    if "fellow" in text:
        return "Fellowship"
    if "part-time" in text or "part time" in text:
        return "Part-time"
    if "contract" in text:
        return "Contract"
    if "entrepreneur in residence" in text or "entrepreneur-in-residence" in text:
        return "Founder / Entrepreneur-in-Residence"
    return "Full-time"


def _date(value):
    if not value:
        return ""
    return str(value)[:10]


def _website(url):
    try:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
    except ValueError:
        return ""


def job_to_row(job):
    status = job.get("status", "")
    today = datetime.now(timezone.utc).date().isoformat()
    notes = (job.get("notes") or "").strip()
    source = job.get("source") or "exa"
    score = job.get("score")
    provenance = f"Synced from Job Finder · source: {source}"
    if score:
        provenance += f" · relevance: {score:.2f}"
    notes = f"{notes}\n{provenance}".strip()

    return [
        job.get("company") or job.get("source_domain") or "",
        _website(job.get("url") or ""),
        _industry(job.get("category"), job.get("title"), job.get("company")),
        job.get("location") or "",
        job.get("title") or "",
        job.get("url") or "",
        _job_type(job.get("title")),
        "High" if status in ("interested", "applied") else "Medium" if status == "saved" else "Low",
        STATUS_MAP.get(status, "Researching"),
        _date(job.get("created_at")) or today,
        today if status == "applied" else "",
        "",
        "",
        "",
        notes,
    ]


def sync_job(job, service=None):
    """Upsert a tracked job into Companies & Roles, keyed by Opportunity URL."""
    if job.get("status") not in STATUS_MAP:
        return {"synced": False, "reason": "status_not_tracked"}
    if not is_configured() and service is None:
        return {"synced": False, "reason": "not_configured"}

    spreadsheet_id = os.environ.get("GOOGLE_SHEETS_SPREADSHEET_ID")
    sheets = service or _service()
    values_api = sheets.spreadsheets().values()
    existing = values_api.get(
        spreadsheetId=spreadsheet_id,
        range=DATA_RANGE,
        majorDimension="ROWS",
    ).execute().get("values", [])

    url = (job.get("url") or "").rstrip("/")
    target_index = None
    first_blank = None
    for index in range(100):
        row = existing[index] if index < len(existing) else []
        existing_url = row[5].rstrip("/") if len(row) > 5 and row[5] else ""
        if existing_url == url:
            target_index = index
            break
        if first_blank is None and not any(row):
            first_blank = index

    if target_index is None:
        target_index = first_blank
    if target_index is None:
        raise RuntimeError("Companies & Roles is full (rows 4–103). Add more formatted rows.")

    sheet_row = target_index + 4
    target_range = f"'{SHEET_NAME}'!A{sheet_row}:O{sheet_row}"
    values_api.update(
        spreadsheetId=spreadsheet_id,
        range=target_range,
        valueInputOption="USER_ENTERED",
        body={"majorDimension": "ROWS", "values": [job_to_row(job)]},
    ).execute()
    return {"synced": True, "range": target_range}
