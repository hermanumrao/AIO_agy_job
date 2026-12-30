#!/usr/bin/env python3
"""Event-sourced SQLite + auto-synced Markdown application pipeline tracker.

Pure Python standard library (sqlite3 + csv + json).
Stores candidate pipeline state privately (chmod 0600) in:
  <state_dir>/tracker.db
and automatically keeps <state_dir>/tracker.md synchronized.

Tables:
- applications & stage_events: full hiring pipeline & funnel analytics
- watchlist: company ATS board targets
- portal_accounts: ZERO-CREDENTIAL non-secret registry of job-portal accounts
  (portal domain, login/signup URL, auth method, password-manager pointer —
  strictly rejects storing passwords, OTPs, cookies, or auth tokens!)
- outreach_log: cold-email / referral outreach ledger with 14-day duplicate
  contact cooldown and daily send-cap checks.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sqlite3
import sys
import urllib.parse
from pathlib import Path
from typing import Any

DEFAULT_STATE_DIR = Path.home() / ".local" / "share" / "job-apply-assistant"

VALID_STATUSES = (
    "saved",
    "drafted",
    "pending_verification",
    "applied",
    "screen",
    "interview",
    "offer",
    "accepted",
    "rejected",
    "withdrawn",
    "skipped",
    "ghosted",
)
TERMINAL_STATUSES = frozenset({"accepted", "rejected", "withdrawn", "skipped", "ghosted"})
RESPONDED_STATUSES = frozenset({"screen", "interview", "offer", "accepted"})

VALID_AUTH_METHODS = (
    "chrome_password_manager",
    "google_sso",
    "magic_link",
    "passkey",
    "external_password_manager",
)
VALID_ACCOUNT_STATUSES = ("needed", "created_by_user", "verified", "sso_linked")

VALID_OUTREACH_PROVENANCE = (
    "verified_public",
    "company_careers_inbox",
    "user_supplied",
    "unverified_pattern",
)
VALID_OUTREACH_CHANNELS = ("gmail_compose", "eml_draft", "linkedin_note", "referral_blurb")
VALID_OUTREACH_STATUSES = ("drafted", "opened_in_gmail", "sent_confirmed", "replied", "bounced", "skipped")

# Zero-Credential Boundary guardrail: reject secret/password/token patterns from DB fields.
SECRET_VALUE_RE = re.compile(
    r"(?:password\s*[:=]\s*\S+|passcode\s*[:=]\s*\S+|otp\s*[:=]\s*\d{4,8}|"
    r"app[-_ ]?password\s*[:=]\s*\S+|bearer\s+[A-Za-z0-9._-]{16,}|"
    r"ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z\-_]{30,}|"
    r"-----BEGIN\s+(?:RSA\s+|EC\s+|OPENSSH\s+)?PRIVATE\s+KEY-----)",
    re.I,
)

TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ref", "referer", "referrer", "source", "src", "gh_src", "lever-source",
    "ashby_jid", "trk",
})

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company TEXT NOT NULL,
    company_norm TEXT NOT NULL,
    role TEXT NOT NULL,
    role_norm TEXT NOT NULL,
    ats TEXT DEFAULT '',
    url TEXT DEFAULT '',
    canonical_url TEXT DEFAULT '',
    status TEXT NOT NULL,
    gate TEXT DEFAULT '',
    source TEXT DEFAULT 'ats_direct',
    fit_score REAL,
    resume_version TEXT DEFAULT '',
    screenshot TEXT DEFAULT '',
    user_notes TEXT DEFAULT '',
    system_notes TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    applied_at TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_apps_company_norm ON applications(company_norm);
CREATE INDEX IF NOT EXISTS idx_apps_canonical_url ON applications(canonical_url);
CREATE INDEX IF NOT EXISTS idx_apps_status ON applications(status);

CREATE TABLE IF NOT EXISTS stage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL,
    from_status TEXT DEFAULT '',
    to_status TEXT NOT NULL,
    event_date TEXT NOT NULL,
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY(application_id) REFERENCES applications(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ats TEXT NOT NULL,
    slug TEXT NOT NULL,
    company TEXT DEFAULT '',
    added_at TEXT NOT NULL,
    UNIQUE(ats, slug)
);

CREATE TABLE IF NOT EXISTS portal_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    portal_domain TEXT NOT NULL UNIQUE,
    company TEXT NOT NULL,
    company_norm TEXT NOT NULL,
    ats TEXT DEFAULT '',
    login_url TEXT DEFAULT '',
    signup_url TEXT DEFAULT '',
    login_email_ref TEXT DEFAULT 'profile.email',
    auth_method TEXT NOT NULL DEFAULT 'chrome_password_manager',
    credential_vault_ref TEXT DEFAULT 'Chrome Password Manager',
    account_status TEXT NOT NULL DEFAULT 'created_by_user',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_used_at TEXT DEFAULT '',
    notes TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_portal_company_norm ON portal_accounts(company_norm);

CREATE TABLE IF NOT EXISTS outreach_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER,
    company TEXT NOT NULL,
    company_norm TEXT NOT NULL,
    role TEXT DEFAULT '',
    recipient_name TEXT DEFAULT '',
    recipient_title TEXT DEFAULT '',
    recipient_email TEXT NOT NULL,
    recipient_email_norm TEXT NOT NULL,
    email_provenance TEXT NOT NULL DEFAULT 'verified_public',
    sender_email TEXT DEFAULT '',
    channel TEXT NOT NULL DEFAULT 'gmail_compose',
    subject TEXT DEFAULT '',
    body_preview TEXT DEFAULT '',
    attachment_path TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'drafted',
    sent_at TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    notes TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_outreach_email_norm ON outreach_log(recipient_email_norm);
CREATE INDEX IF NOT EXISTS idx_outreach_sent_at ON outreach_log(sent_at);
"""


def assert_no_secret_material(*values: str) -> None:
    """Enforce Zero-Credential Boundary: never persist passwords, OTPs, keys, or tokens."""
    for val in values:
        if val and SECRET_VALUE_RE.search(val):
            raise ValueError(
                "Zero-Credential Boundary: refusing to store passwords, OTPs, API keys, or auth tokens "
                "in tracker.db. Save passwords only inside Chrome Password Manager, Passkeys, or your "
                "external password manager, and store only the non-secret reference label here."
            )


def norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def normalize_domain(domain_or_url: str) -> str:
    s = (domain_or_url or "").strip().lower()
    if "://" in s:
        p = urllib.parse.urlsplit(s)
        host = (p.hostname or "").lower()
        return host
    return s.split("/", 1)[0].strip()


def canonicalize_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        p = urllib.parse.urlsplit(raw)
        if p.scheme.lower() not in ("http", "https"):
            return raw
        qs = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if k.lower() not in TRACKING_PARAMS]
        return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", urllib.parse.urlencode(qs), ""))
    except Exception:
        return raw


def today_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def validate_date(date_str: str) -> str:
    s = (date_str or "").strip()
    if not s:
        return today_iso()
    dt.date.fromisoformat(s)
    return s


def open_db(state_dir: Path) -> sqlite3.Connection:
    state_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(state_dir, 0o700)
    except OSError:
        pass
    db_path = state_dir / "tracker.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    try:
        os.chmod(db_path, 0o600)
    except OSError:
        pass
    return conn


def _esc_md(s: Any) -> str:
    return str(s or "").replace("|", "\\|").replace("\n", " ").strip()


def sync_markdown(conn: sqlite3.Connection, state_dir: Path) -> Path:
    """Atomically render tracker.md keeping v1.1 sections + portal accounts & outreach summary."""
    rows = conn.execute("SELECT * FROM applications ORDER BY id DESC").fetchall()
    portals = conn.execute("SELECT * FROM portal_accounts ORDER BY company_norm, portal_domain").fetchall()
    outreach_rows = conn.execute("SELECT * FROM outreach_log ORDER BY id DESC LIMIT 50").fetchall()

    pending = [r for r in rows if r["status"] == "pending_verification"]
    submitted = [r for r in rows if r["status"] in ("applied", "screen", "interview", "offer", "accepted", "rejected", "withdrawn", "ghosted")]
    skipped = [r for r in rows if r["status"] == "skipped"]
    pipeline = [r for r in rows if r["status"] in ("saved", "drafted", "screen", "interview", "offer")]

    lines = [
        "# Job Application Tracker",
        "",
        f"<!-- Auto-synced from tracker.db at {now_iso()} -->",
        "",
        "## Pending Manual Verifications",
        "",
        "| # | Company | Role | ATS | Gate | Link | Notes |",
        "|---|---|---|---|---|---|---|",
    ]
    for idx, r in enumerate(pending, 1):
        notes = "; ".join(x for x in (r["user_notes"], r["system_notes"]) if x)
        lines.append(
            f"| {idx} | {_esc_md(r['company'])} | {_esc_md(r['role'])} | {_esc_md(r['ats'])} | "
            f"{_esc_md(r['gate'])} | {_esc_md(r['url'])} | {_esc_md(notes)} |"
        )

    lines.extend([
        "",
        "## Submitted",
        "",
        "| Date | Company | Role | Link | Screenshot | Notes |",
        "|---|---|---|---|---|---|",
    ])
    for r in submitted:
        date_col = r["applied_at"] or r["updated_at"][:10]
        tag = f"[{r['status']}]"
        notes = " ".join(x for x in (tag, r["resume_version"] and f"resume={r['resume_version']}", r["user_notes"], r["system_notes"]) if x)
        lines.append(
            f"| {_esc_md(date_col)} | {_esc_md(r['company'])} | {_esc_md(r['role'])} | "
            f"{_esc_md(r['url'])} | {_esc_md(r['screenshot'])} | {_esc_md(notes)} |"
        )

    lines.extend([
        "",
        "## Skipped",
        "",
        "| Company | Role | Link | Reason |",
        "|---|---|---|---|",
    ])
    for r in skipped:
        reason = "; ".join(x for x in (r["user_notes"], r["system_notes"], r["gate"]) if x)
        lines.append(f"| {_esc_md(r['company'])} | {_esc_md(r['role'])} | {_esc_md(r['url'])} | {_esc_md(reason)} |")

    if pipeline:
        lines.extend([
            "",
            "## Active Pipeline (Saved / Interviewing / Offer)",
            "",
            "| ID | Status | Company | Role | Source | Fit | Updated |",
            "|---:|---|---|---|---|---:|---|",
        ])
        for r in pipeline:
            fit_s = f"{r['fit_score']:.0f}" if r["fit_score"] is not None else "-"
            lines.append(
                f"| {r['id']} | {_esc_md(r['status'])} | {_esc_md(r['company'])} | {_esc_md(r['role'])} | "
                f"{_esc_md(r['source'])} | {fit_s} | {_esc_md(r['updated_at'][:10])} |"
            )

    if portals:
        lines.extend([
            "",
            "## Portal Accounts (Non-Secret Registry)",
            "",
            "| Company | Portal Domain | ATS | Auth Method | Credential Vault Ref | Status | Last Used |",
            "|---|---|---|---|---|---|---|",
        ])
        for p in portals:
            lines.append(
                f"| {_esc_md(p['company'])} | {_esc_md(p['portal_domain'])} | {_esc_md(p['ats'])} | "
                f"{_esc_md(p['auth_method'])} | {_esc_md(p['credential_vault_ref'])} | "
                f"{_esc_md(p['account_status'])} | {_esc_md((p['last_used_at'] or p['updated_at'])[:10])} |"
            )

    if outreach_rows:
        lines.extend([
            "",
            "## Outreach Log (Recent 50)",
            "",
            "| ID | Status | Date | Company | Recipient | Provenance | Channel | Subject |",
            "|---:|---|---|---|---|---|---|---|",
        ])
        for o in outreach_rows:
            dt_col = (o["sent_at"] or o["updated_at"])[:10]
            recip = f"{o['recipient_name']} <{o['recipient_email']}>".strip()
            lines.append(
                f"| {o['id']} | {_esc_md(o['status'])} | {_esc_md(dt_col)} | {_esc_md(o['company'])} | "
                f"{_esc_md(recip)} | {_esc_md(o['email_provenance'])} | {_esc_md(o['channel'])} | {_esc_md(o['subject'])} |"
            )

    md_path = state_dir / "tracker.md"
    tmp_path = state_dir / ".tracker.md.tmp"
    tmp_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, md_path)
    return md_path


# ---------------------------------------------------------------------------
# Applications CRUD & Analytics
# ---------------------------------------------------------------------------


def add_application(
    conn: sqlite3.Connection,
    state_dir: Path,
    *,
    company: str,
    role: str,
    status: str = "saved",
    ats: str = "",
    url: str = "",
    gate: str = "",
    source: str = "ats_direct",
    fit_score: float | None = None,
    resume_version: str = "",
    screenshot: str = "",
    user_notes: str = "",
    system_notes: str = "",
    event_date: str = "",
) -> dict[str, Any]:
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status {status!r}; expected one of {VALID_STATUSES}")
    assert_no_secret_material(user_notes, system_notes)
    edate = validate_date(event_date)
    ts = now_iso()
    applied_at = edate if status == "applied" else ""
    cur = conn.execute(
        """
        INSERT INTO applications (
            company, company_norm, role, role_norm, ats, url, canonical_url,
            status, gate, source, fit_score, resume_version, screenshot,
            user_notes, system_notes, created_at, updated_at, applied_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            company.strip(), norm_key(company), role.strip(), norm_key(role),
            ats.strip(), url.strip(), canonicalize_url(url),
            status, gate.strip(), source.strip() or "ats_direct",
            fit_score, resume_version.strip(), screenshot.strip(),
            user_notes.strip(), system_notes.strip(), ts, ts, applied_at,
        ),
    )
    app_id = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO stage_events (application_id, from_status, to_status, event_date, note, created_at) VALUES (?, '', ?, ?, ?, ?)",
        (app_id, status, edate, user_notes.strip() or system_notes.strip(), ts),
    )
    conn.commit()
    sync_markdown(conn, state_dir)
    return dict(conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone())


def move_application(
    conn: sqlite3.Connection,
    state_dir: Path,
    *,
    app_id: int,
    to_status: str,
    event_date: str = "",
    note: str = "",
    screenshot: str = "",
    force: bool = False,
) -> dict[str, Any]:
    if to_status not in VALID_STATUSES:
        raise ValueError(f"Invalid status {to_status!r}")
    assert_no_secret_material(note)
    row = conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()
    if not row:
        raise ValueError(f"Application id={app_id} not found")
    cur_status = row["status"]
    if cur_status in TERMINAL_STATUSES and not force:
        raise ValueError(f"Application {app_id} is in terminal status '{cur_status}'; pass --force to reopen")

    edate = validate_date(event_date)
    last_ev = conn.execute(
        "SELECT event_date FROM stage_events WHERE application_id = ? ORDER BY id DESC LIMIT 1",
        (app_id,),
    ).fetchone()
    if last_ev and edate < last_ev["event_date"] and not force:
        raise ValueError(f"Event date {edate} precedes previous stage date {last_ev['event_date']} (use --force to override)")

    ts = now_iso()
    applied_at = row["applied_at"] or (edate if to_status == "applied" else "")
    new_shot = screenshot.strip() or row["screenshot"]
    new_notes = f"{row['user_notes']}; {note.strip()}".strip("; ") if note.strip() else row["user_notes"]

    conn.execute(
        "UPDATE applications SET status = ?, updated_at = ?, applied_at = ?, screenshot = ?, user_notes = ? WHERE id = ?",
        (to_status, ts, applied_at, new_shot, new_notes, app_id),
    )
    conn.execute(
        "INSERT INTO stage_events (application_id, from_status, to_status, event_date, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (app_id, cur_status, to_status, edate, note.strip(), ts),
    )
    conn.commit()
    sync_markdown(conn, state_dir)
    return dict(conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone())


def check_has_applied(
    conn: sqlite3.Connection,
    *,
    url: str = "",
    company: str = "",
    role: str = "",
    window_days: int = 30,
) -> dict[str, Any]:
    matches: list[dict[str, Any]] = []
    canon = canonicalize_url(url)
    if canon:
        for r in conn.execute("SELECT * FROM applications WHERE canonical_url = ?", (canon,)).fetchall():
            matches.append({"match_type": "exact_url", **dict(r)})
    if company:
        cn = norm_key(company)
        rn = norm_key(role)
        for r in conn.execute("SELECT * FROM applications WHERE company_norm = ?", (cn,)).fetchall():
            if any(m["id"] == r["id"] for m in matches):
                continue
            if rn and r["role_norm"] == rn:
                matches.append({"match_type": "company_and_role", **dict(r)})
            else:
                matches.append({"match_type": "same_company", **dict(r)})

    cutoff = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=window_days)).isoformat()
    recent_company_apps = [
        m for m in matches
        if m["status"] not in ("skipped", "saved") and (m.get("applied_at") or m["created_at"][:10]) >= cutoff
    ]
    return {
        "duplicate_found": any(m["match_type"] in ("exact_url", "company_and_role") for m in matches),
        "company_recent_count": len(recent_company_apps),
        "window_days": window_days,
        "matches": matches,
    }


def compute_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = conn.execute("SELECT * FROM applications").fetchall()
    events = conn.execute("SELECT * FROM stage_events ORDER BY application_id, id").fetchall()

    by_status: dict[str, int] = {}
    by_source: dict[str, dict[str, int]] = {}
    today = dt.datetime.now(dt.timezone.utc).date()
    week_cut = (today - dt.timedelta(days=7)).isoformat()
    month_cut = (today - dt.timedelta(days=30)).isoformat()
    applied_7d = 0
    applied_30d = 0

    for r in rows:
        st = r["status"]
        by_status[st] = by_status.get(st, 0) + 1
        src = r["source"] or "unknown"
        by_source.setdefault(src, {"total": 0, "applied_plus": 0, "responded": 0})
        by_source[src]["total"] += 1
        if st not in ("saved", "drafted", "skipped"):
            by_source[src]["applied_plus"] += 1
            ad = r["applied_at"] or r["created_at"][:10]
            if ad >= week_cut:
                applied_7d += 1
            if ad >= month_cut:
                applied_30d += 1
        if st in RESPONDED_STATUSES:
            by_source[src]["responded"] += 1

    ev_by_app: dict[int, list[sqlite3.Row]] = {}
    for e in events:
        ev_by_app.setdefault(e["application_id"], []).append(e)

    stage_durations: dict[str, list[int]] = {}
    for evs in ev_by_app.values():
        for prev_e, next_e in zip(evs, evs[1:]):
            try:
                d1 = dt.date.fromisoformat(prev_e["event_date"])
                d2 = dt.date.fromisoformat(next_e["event_date"])
                delta = max(0, (d2 - d1).days)
                key = f"{prev_e['to_status']}->{next_e['to_status']}"
                stage_durations.setdefault(key, []).append(delta)
            except Exception:
                pass

    avg_days = {k: round(sum(v) / len(v), 1) for k, v in stage_durations.items()}
    applied_total = sum(v for k, v in by_status.items() if k not in ("saved", "drafted", "skipped", "pending_verification"))
    responded_total = sum(v for k, v in by_status.items() if k in RESPONDED_STATUSES)
    interviews_total = sum(v for k, v in by_status.items() if k in ("interview", "offer", "accepted"))
    offers_total = sum(v for k, v in by_status.items() if k in ("offer", "accepted"))

    source_rates = {
        src: {
            **cnts,
            "response_rate": round(cnts["responded"] / cnts["applied_plus"], 3) if cnts["applied_plus"] else 0.0,
        }
        for src, cnts in by_source.items()
    }

    portal_count = conn.execute("SELECT COUNT(*) FROM portal_accounts").fetchone()[0]
    outreach_sent = conn.execute("SELECT COUNT(*) FROM outreach_log WHERE status IN ('sent_confirmed', 'replied')").fetchone()[0]
    outreach_replied = conn.execute("SELECT COUNT(*) FROM outreach_log WHERE status = 'replied'").fetchone()[0]

    return {
        "total_records": len(rows),
        "applied_last_7d": applied_7d,
        "applied_last_30d": applied_30d,
        "counts_by_status": by_status,
        "funnel": {
            "applied_or_beyond": applied_total,
            "responded_screen_plus": responded_total,
            "interview_plus": interviews_total,
            "offers": offers_total,
            "overall_response_rate": round(responded_total / applied_total, 3) if applied_total else 0.0,
            "interview_rate": round(interviews_total / applied_total, 3) if applied_total else 0.0,
        },
        "by_source": source_rates,
        "avg_days_between_stages": avg_days,
        "portal_accounts_registered": portal_count,
        "outreach": {
            "sent_confirmed": outreach_sent,
            "replied": outreach_replied,
            "reply_rate": round(outreach_replied / outreach_sent, 3) if outreach_sent else 0.0,
        },
    }


def find_followups(conn: sqlite3.Connection, *, days: int = 7, pending_days: int = 2) -> dict[str, Any]:
    today = dt.datetime.now(dt.timezone.utc).date()
    due_applied: list[dict[str, Any]] = []
    stale_pending: list[dict[str, Any]] = []

    for r in conn.execute("SELECT * FROM applications WHERE status IN ('applied', 'screen', 'interview', 'pending_verification')").fetchall():
        ref_date_s = (r["applied_at"] or r["updated_at"][:10]) if r["status"] == "applied" else r["updated_at"][:10]
        try:
            age = (today - dt.date.fromisoformat(ref_date_s)).days
        except Exception:
            age = 0
        rec = dict(r)
        rec["days_since_update"] = age
        if r["status"] == "pending_verification" and age >= pending_days:
            stale_pending.append(rec)
        elif r["status"] in ("applied", "screen", "interview") and age >= days:
            rec["recommended_action"] = "mark_ghosted_or_final_ping" if age >= 21 else "send_polite_followup"
            due_applied.append(rec)

    return {
        "followup_threshold_days": days,
        "pending_threshold_days": pending_days,
        "due_followups": due_applied,
        "stale_pending_verifications": stale_pending,
    }


# ---------------------------------------------------------------------------
# Zero-Credential Portal Accounts Registry
# ---------------------------------------------------------------------------


def upsert_portal_account(
    conn: sqlite3.Connection,
    state_dir: Path,
    *,
    portal_domain: str,
    company: str,
    ats: str = "",
    login_url: str = "",
    signup_url: str = "",
    login_email_ref: str = "profile.email",
    auth_method: str = "chrome_password_manager",
    credential_vault_ref: str = "Chrome Password Manager",
    account_status: str = "created_by_user",
    notes: str = "",
) -> dict[str, Any]:
    if auth_method not in VALID_AUTH_METHODS:
        raise ValueError(f"Invalid auth_method {auth_method!r}; expected one of {VALID_AUTH_METHODS}")
    if account_status not in VALID_ACCOUNT_STATUSES:
        raise ValueError(f"Invalid account_status {account_status!r}; expected one of {VALID_ACCOUNT_STATUSES}")
    assert_no_secret_material(login_email_ref, credential_vault_ref, notes)
    dom = normalize_domain(portal_domain or login_url or signup_url)
    if not dom:
        raise ValueError("portal_domain (or valid login_url/signup_url) is required")
    ts = now_iso()
    existing = conn.execute("SELECT * FROM portal_accounts WHERE portal_domain = ?", (dom,)).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE portal_accounts
            SET company = ?, company_norm = ?, ats = ?, login_url = ?, signup_url = ?,
                login_email_ref = ?, auth_method = ?, credential_vault_ref = ?,
                account_status = ?, updated_at = ?, last_used_at = ?, notes = ?
            WHERE portal_domain = ?
            """,
            (
                company.strip() or existing["company"],
                norm_key(company or existing["company"]),
                ats.strip() or existing["ats"],
                login_url.strip() or existing["login_url"],
                signup_url.strip() or existing["signup_url"],
                login_email_ref.strip() or existing["login_email_ref"],
                auth_method,
                credential_vault_ref.strip() or existing["credential_vault_ref"],
                account_status,
                ts,
                ts,
                notes.strip() or existing["notes"],
                dom,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO portal_accounts (
                portal_domain, company, company_norm, ats, login_url, signup_url,
                login_email_ref, auth_method, credential_vault_ref, account_status,
                created_at, updated_at, last_used_at, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                dom, company.strip(), norm_key(company), ats.strip(),
                login_url.strip(), signup_url.strip(), login_email_ref.strip() or "profile.email",
                auth_method, credential_vault_ref.strip() or "Chrome Password Manager",
                account_status, ts, ts, ts, notes.strip(),
            ),
        )
    conn.commit()
    sync_markdown(conn, state_dir)
    return dict(conn.execute("SELECT * FROM portal_accounts WHERE portal_domain = ?", (dom,)).fetchone())


# ---------------------------------------------------------------------------
# Outreach Ledger & Cooldown Guardrails
# ---------------------------------------------------------------------------


def can_contact_recipient(
    conn: sqlite3.Connection,
    *,
    recipient_email: str,
    cooldown_days: int = 14,
    daily_cap: int = 5,
) -> dict[str, Any]:
    em_norm = (recipient_email or "").strip().lower()
    today = dt.datetime.now(dt.timezone.utc).date()
    today_prefix = today.isoformat()
    cut = (today - dt.timedelta(days=cooldown_days)).isoformat()

    recent_to_recipient = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM outreach_log WHERE recipient_email_norm = ? AND status IN ('opened_in_gmail', 'sent_confirmed', 'replied') ORDER BY id DESC",
            (em_norm,),
        ).fetchall()
        if (r["sent_at"] or r["updated_at"])[:10] >= cut
    ]
    sent_today = conn.execute(
        "SELECT COUNT(*) FROM outreach_log WHERE status IN ('opened_in_gmail', 'sent_confirmed') AND substr(COALESCE(NULLIF(sent_at, ''), updated_at), 1, 10) = ?",
        (today_prefix,),
    ).fetchone()[0]

    reasons: list[str] = []
    if recent_to_recipient:
        reasons.append(f"Contacted {recipient_email} within last {cooldown_days} days")
    if sent_today >= daily_cap:
        reasons.append(f"Daily outreach cap reached ({sent_today}/{daily_cap} today)")

    return {
        "allowed": len(reasons) == 0,
        "recipient_email": recipient_email,
        "cooldown_days": cooldown_days,
        "sent_today": sent_today,
        "daily_cap": daily_cap,
        "reasons": reasons,
        "recent_history": recent_to_recipient[:5],
    }


def add_outreach_record(
    conn: sqlite3.Connection,
    state_dir: Path,
    *,
    company: str,
    recipient_email: str,
    role: str = "",
    recipient_name: str = "",
    recipient_title: str = "",
    email_provenance: str = "verified_public",
    sender_email: str = "",
    channel: str = "gmail_compose",
    subject: str = "",
    body_preview: str = "",
    attachment_path: str = "",
    status: str = "drafted",
    application_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    if email_provenance not in VALID_OUTREACH_PROVENANCE:
        raise ValueError(f"Invalid email_provenance {email_provenance!r}")
    if channel not in VALID_OUTREACH_CHANNELS:
        raise ValueError(f"Invalid channel {channel!r}")
    if status not in VALID_OUTREACH_STATUSES:
        raise ValueError(f"Invalid status {status!r}")
    assert_no_secret_material(subject, body_preview, notes)
    ts = now_iso()
    sent_at = ts if status in ("opened_in_gmail", "sent_confirmed") else ""
    cur = conn.execute(
        """
        INSERT INTO outreach_log (
            application_id, company, company_norm, role, recipient_name, recipient_title,
            recipient_email, recipient_email_norm, email_provenance, sender_email, channel,
            subject, body_preview, attachment_path, status, sent_at, created_at, updated_at, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            application_id, company.strip(), norm_key(company), role.strip(),
            recipient_name.strip(), recipient_title.strip(),
            recipient_email.strip(), recipient_email.strip().lower(),
            email_provenance, sender_email.strip(), channel,
            subject.strip(), body_preview.strip()[:400], attachment_path.strip(),
            status, sent_at, ts, ts, notes.strip(),
        ),
    )
    oid = int(cur.lastrowid)
    conn.commit()
    sync_markdown(conn, state_dir)
    return dict(conn.execute("SELECT * FROM outreach_log WHERE id = ?", (oid,)).fetchone())


def update_outreach_status(
    conn: sqlite3.Connection,
    state_dir: Path,
    *,
    outreach_id: int,
    status: str,
    note: str = "",
) -> dict[str, Any]:
    if status not in VALID_OUTREACH_STATUSES:
        raise ValueError(f"Invalid status {status!r}")
    assert_no_secret_material(note)
    row = conn.execute("SELECT * FROM outreach_log WHERE id = ?", (outreach_id,)).fetchone()
    if not row:
        raise ValueError(f"Outreach record id={outreach_id} not found")
    ts = now_iso()
    sent_at = row["sent_at"] or (ts if status in ("opened_in_gmail", "sent_confirmed") else "")
    new_note = f"{row['notes']}; {note.strip()}".strip("; ") if note.strip() else row["notes"]
    conn.execute(
        "UPDATE outreach_log SET status = ?, sent_at = ?, updated_at = ?, notes = ? WHERE id = ?",
        (status, sent_at, ts, new_note, outreach_id),
    )
    conn.commit()
    sync_markdown(conn, state_dir)
    return dict(conn.execute("SELECT * FROM outreach_log WHERE id = ?", (outreach_id,)).fetchone())


# ---------------------------------------------------------------------------
# Import / Export
# ---------------------------------------------------------------------------


def import_existing_markdown(conn: sqlite3.Connection, state_dir: Path, md_path: Path) -> int:
    if not md_path.is_file():
        return 0
    section = ""
    imported = 0
    for ln in md_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = ln.strip()
        if s.startswith("## "):
            section = s[3:].strip().lower()
            continue
        if not s.startswith("|") or s.startswith("|---") or "| Company |" in s:
            continue
        cols = [c.strip() for c in s.strip("|").split("|")]
        if len(cols) < 4:
            continue
        if "pending" in section and len(cols) >= 7:
            company, role, ats, gate, url, notes = cols[1], cols[2], cols[3], cols[4], cols[5], cols[6]
            status, edate, shot = "pending_verification", today_iso(), ""
        elif "submitted" in section and len(cols) >= 6:
            edate, company, role, url, shot, notes = cols[0], cols[1], cols[2], cols[3], cols[4], cols[5]
            ats, gate, status = "", "", "applied"
        elif "skipped" in section and len(cols) >= 4:
            company, role, url, notes = cols[0], cols[1], cols[2], cols[3]
            ats, gate, status, edate, shot = "", "", "skipped", today_iso(), ""
        else:
            continue
        if not company or not role:
            continue
        dup = check_has_applied(conn, url=url, company=company, role=role)
        if dup["duplicate_found"]:
            continue
        try:
            validate_date(edate)
        except Exception:
            edate = today_iso()
        add_application(
            conn, state_dir,
            company=company, role=role, status=status, ats=ats, url=url,
            gate=gate, screenshot=shot, user_notes=notes, event_date=edate,
        )
        imported += 1
    return imported


def export_csv(conn: sqlite3.Connection, out_path: Path) -> int:
    rows = conn.execute("SELECT * FROM applications ORDER BY id ASC").fetchall()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "id", "company", "role", "status", "ats", "source", "fit_score",
        "applied_at", "updated_at", "url", "gate", "resume_version",
        "screenshot", "user_notes", "system_notes",
    ]
    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r[k] for k in fields})
    os.chmod(out_path, 0o600)
    return len(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="SQLite + Markdown event-sourced job application tracker.")
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR), help="Candidate state directory.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Initialize tracker.db and tracker.md privately (chmod 0600).")

    p_add = sub.add_parser("add", help="Add a new tracked application.")
    p_add.add_argument("--company", required=True)
    p_add.add_argument("--role", required=True)
    p_add.add_argument("--status", choices=VALID_STATUSES, default="saved")
    p_add.add_argument("--ats", default="")
    p_add.add_argument("--url", default="")
    p_add.add_argument("--gate", default="")
    p_add.add_argument("--source", default="ats_direct")
    p_add.add_argument("--fit-score", type=float, default=None)
    p_add.add_argument("--resume-version", default="")
    p_add.add_argument("--screenshot", default="")
    p_add.add_argument("--notes", default="")
    p_add.add_argument("--system-notes", default="")
    p_add.add_argument("--date", default="")

    p_mv = sub.add_parser("move", help="Transition an application to a new lifecycle stage.")
    p_mv.add_argument("--id", type=int, required=True)
    p_mv.add_argument("--status", choices=VALID_STATUSES, required=True)
    p_mv.add_argument("--date", default="")
    p_mv.add_argument("--note", default="")
    p_mv.add_argument("--screenshot", default="")
    p_mv.add_argument("--force", action="store_true")

    p_ls = sub.add_parser("list", help="List tracked applications.")
    p_ls.add_argument("--status", default="")
    p_ls.add_argument("--company", default="")

    sub.add_parser("stats", help="Compute conversion funnel, source response rates, and avg stage days.")

    p_fu = sub.add_parser("followup", help="List overdue applications and stale pending verifications.")
    p_fu.add_argument("--days", type=int, default=7)
    p_fu.add_argument("--pending-days", type=int, default=2)

    p_dup = sub.add_parser("has-applied", help="Check duplicate URL/company+role and rolling 30-day company cap.")
    p_dup.add_argument("--url", default="")
    p_dup.add_argument("--company", default="")
    p_dup.add_argument("--role", default="")
    p_dup.add_argument("--window-days", type=int, default=30)

    p_csv = sub.add_parser("export-csv", help="Export applications to CSV (chmod 0600).")
    p_csv.add_argument("--out", required=True)

    sub.add_parser("sync-md", help="Regenerate tracker.md from tracker.db.")

    p_imp = sub.add_parser("import-md", help="Import rows from an existing v1.1 tracker.md.")
    p_imp.add_argument("--file", help="Path to tracker.md (defaults to <state_dir>/tracker.md).")

    p_wl = sub.add_parser("watchlist", help="Manage persistent company ATS board watchlist.")
    p_wl.add_argument("action", choices=("add", "list", "remove", "export"))
    p_wl.add_argument("--target", help="ats:slug entry (e.g., greenhouse:stripe)")
    p_wl.add_argument("--company", default="")
    p_wl.add_argument("--out", help="Output path for 'export' action.")

    # Zero-Credential Portal Accounts Registry
    p_pa = sub.add_parser("portal-account", help="Manage non-secret portal account metadata (Zero-Credential Boundary).")
    p_pa.add_argument("action", choices=("add", "get", "list", "mark-used", "remove"))
    p_pa.add_argument("--domain", default="", help="Portal hostname or URL (e.g., acme.wd5.myworkdayjobs.com).")
    p_pa.add_argument("--company", default="")
    p_pa.add_argument("--ats", default="")
    p_pa.add_argument("--login-url", default="")
    p_pa.add_argument("--signup-url", default="")
    p_pa.add_argument("--email-ref", default="profile.email", help="Non-secret email label or 'profile.email'.")
    p_pa.add_argument("--auth-method", choices=VALID_AUTH_METHODS, default="chrome_password_manager")
    p_pa.add_argument("--vault-ref", default="Chrome Password Manager", help="Password manager pointer (NEVER a password).")
    p_pa.add_argument("--status", choices=VALID_ACCOUNT_STATUSES, default="created_by_user")
    p_pa.add_argument("--notes", default="")

    # Outreach Ledger
    p_out = sub.add_parser("outreach", help="Manage cold-email and referral outreach records and cooldown checks.")
    p_out.add_argument("action", choices=("add", "update", "list", "can-contact"))
    p_out.add_argument("--id", type=int, default=None)
    p_out.add_argument("--company", default="")
    p_out.add_argument("--role", default="")
    p_out.add_argument("--recipient-name", default="")
    p_out.add_argument("--recipient-title", default="")
    p_out.add_argument("--recipient-email", default="")
    p_out.add_argument("--provenance", choices=VALID_OUTREACH_PROVENANCE, default="verified_public")
    p_out.add_argument("--sender-email", default="")
    p_out.add_argument("--channel", choices=VALID_OUTREACH_CHANNELS, default="gmail_compose")
    p_out.add_argument("--subject", default="")
    p_out.add_argument("--body-preview", default="")
    p_out.add_argument("--attachment", default="")
    p_out.add_argument("--status", choices=VALID_OUTREACH_STATUSES, default="drafted")
    p_out.add_argument("--app-id", type=int, default=None)
    p_out.add_argument("--cooldown-days", type=int, default=14)
    p_out.add_argument("--daily-cap", type=int, default=5)
    p_out.add_argument("--notes", default="")

    args = parser.parse_args()
    state_dir = Path(args.state_dir).expanduser()
    conn = open_db(state_dir)

    try:
        if args.command == "init":
            md = sync_markdown(conn, state_dir)
            print(json.dumps({"status": "ok", "db": str(state_dir / "tracker.db"), "md": str(md)}, indent=2))
            return 0

        if args.command == "add":
            rec = add_application(
                conn, state_dir,
                company=args.company, role=args.role, status=args.status, ats=args.ats,
                url=args.url, gate=args.gate, source=args.source, fit_score=args.fit_score,
                resume_version=args.resume_version, screenshot=args.screenshot,
                user_notes=args.notes, system_notes=args.system_notes, event_date=args.date,
            )
            print(json.dumps(rec, indent=2, ensure_ascii=False))
            return 0

        if args.command == "move":
            rec = move_application(
                conn, state_dir, app_id=args.id, to_status=args.status,
                event_date=args.date, note=args.note, screenshot=args.screenshot, force=args.force,
            )
            print(json.dumps(rec, indent=2, ensure_ascii=False))
            return 0

        if args.command == "list":
            q = "SELECT * FROM applications WHERE 1=1"
            params: list[Any] = []
            if args.status:
                q += " AND status = ?"
                params.append(args.status)
            if args.company:
                q += " AND company_norm LIKE ?"
                params.append(f"%{norm_key(args.company)}%")
            q += " ORDER BY id DESC"
            rows = [dict(r) for r in conn.execute(q, params).fetchall()]
            print(json.dumps({"count": len(rows), "applications": rows}, indent=2, ensure_ascii=False))
            return 0

        if args.command == "stats":
            print(json.dumps(compute_stats(conn), indent=2, ensure_ascii=False))
            return 0

        if args.command == "followup":
            print(json.dumps(find_followups(conn, days=args.days, pending_days=args.pending_days), indent=2, ensure_ascii=False))
            return 0

        if args.command == "has-applied":
            print(json.dumps(check_has_applied(conn, url=args.url, company=args.company, role=args.role, window_days=args.window_days), indent=2, ensure_ascii=False))
            return 0

        if args.command == "export-csv":
            out = Path(args.out).expanduser()
            n = export_csv(conn, out)
            print(json.dumps({"status": "ok", "exported_rows": n, "path": str(out)}, indent=2))
            return 0

        if args.command == "sync-md":
            md = sync_markdown(conn, state_dir)
            print(json.dumps({"status": "ok", "md": str(md)}, indent=2))
            return 0

        if args.command == "import-md":
            src = Path(args.file).expanduser() if args.file else (state_dir / "tracker.md")
            n = import_existing_markdown(conn, state_dir, src)
            print(json.dumps({"status": "ok", "imported": n, "source": str(src)}, indent=2))
            return 0

        if args.command == "watchlist":
            if args.action == "add":
                if not args.target or ":" not in args.target:
                    raise ValueError("--target must be 'ats:slug'")
                ats, slug = [x.strip() for x in args.target.split(":", 1)]
                conn.execute(
                    "INSERT OR REPLACE INTO watchlist (ats, slug, company, added_at) VALUES (?, ?, ?, ?)",
                    (ats.lower(), slug, args.company.strip() or slug, now_iso()),
                )
                conn.commit()
                print(json.dumps({"status": "ok", "target": f"{ats.lower()}:{slug}"}))
                return 0
            if args.action == "remove":
                if not args.target or ":" not in args.target:
                    raise ValueError("--target must be 'ats:slug'")
                ats, slug = [x.strip() for x in args.target.split(":", 1)]
                conn.execute("DELETE FROM watchlist WHERE ats = ? AND slug = ?", (ats.lower(), slug))
                conn.commit()
                print(json.dumps({"status": "ok", "removed": f"{ats.lower()}:{slug}"}))
                return 0
            rows = [dict(r) for r in conn.execute("SELECT * FROM watchlist ORDER BY ats, slug").fetchall()]
            targets = [f"{r['ats']}:{r['slug']}" for r in rows]
            if args.action == "export":
                out_p = Path(args.out).expanduser() if args.out else (state_dir / "watchlist.json")
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps({"targets": targets}, indent=2) + "\n", encoding="utf-8")
                os.chmod(out_p, 0o600)
                print(json.dumps({"status": "ok", "count": len(targets), "path": str(out_p)}))
                return 0
            print(json.dumps({"count": len(rows), "targets": targets, "watchlist": rows}, indent=2))
            return 0

        if args.command == "portal-account":
            if args.action == "add":
                rec = upsert_portal_account(
                    conn, state_dir,
                    portal_domain=args.domain, company=args.company or normalize_domain(args.domain),
                    ats=args.ats, login_url=args.login_url, signup_url=args.signup_url,
                    login_email_ref=args.email_ref, auth_method=args.auth_method,
                    credential_vault_ref=args.vault_ref, account_status=args.status, notes=args.notes,
                )
                print(json.dumps(rec, indent=2, ensure_ascii=False))
                return 0
            if args.action == "get":
                dom = normalize_domain(args.domain or args.login_url)
                if dom:
                    rows = [dict(r) for r in conn.execute("SELECT * FROM portal_accounts WHERE portal_domain = ?", (dom,)).fetchall()]
                elif args.company:
                    rows = [dict(r) for r in conn.execute("SELECT * FROM portal_accounts WHERE company_norm LIKE ?", (f"%{norm_key(args.company)}%",)).fetchall()]
                else:
                    raise ValueError("Provide --domain or --company for portal-account get")
                print(json.dumps({"found": len(rows) > 0, "accounts": rows}, indent=2, ensure_ascii=False))
                return 0
            if args.action == "mark-used":
                dom = normalize_domain(args.domain or args.login_url)
                if not dom:
                    raise ValueError("Provide --domain for portal-account mark-used")
                ts = now_iso()
                cur = conn.execute("UPDATE portal_accounts SET last_used_at = ?, updated_at = ? WHERE portal_domain = ?", (ts, ts, dom))
                conn.commit()
                if cur.rowcount == 0:
                    raise ValueError(f"No portal_account found for {dom}")
                sync_markdown(conn, state_dir)
                print(json.dumps({"status": "ok", "portal_domain": dom, "last_used_at": ts}))
                return 0
            if args.action == "remove":
                dom = normalize_domain(args.domain)
                conn.execute("DELETE FROM portal_accounts WHERE portal_domain = ?", (dom,))
                conn.commit()
                sync_markdown(conn, state_dir)
                print(json.dumps({"status": "ok", "removed": dom}))
                return 0
            rows = [dict(r) for r in conn.execute("SELECT * FROM portal_accounts ORDER BY company_norm, portal_domain").fetchall()]
            print(json.dumps({"count": len(rows), "accounts": rows}, indent=2, ensure_ascii=False))
            return 0

        if args.command == "outreach":
            if args.action == "can-contact":
                if not args.recipient_email:
                    raise ValueError("--recipient-email is required for outreach can-contact")
                res = can_contact_recipient(
                    conn, recipient_email=args.recipient_email,
                    cooldown_days=args.cooldown_days, daily_cap=args.daily_cap,
                )
                print(json.dumps(res, indent=2, ensure_ascii=False))
                return 0
            if args.action == "add":
                if not args.company or not args.recipient_email:
                    raise ValueError("--company and --recipient-email are required for outreach add")
                rec = add_outreach_record(
                    conn, state_dir,
                    company=args.company, recipient_email=args.recipient_email,
                    role=args.role, recipient_name=args.recipient_name,
                    recipient_title=args.recipient_title, email_provenance=args.provenance,
                    sender_email=args.sender_email, channel=args.channel,
                    subject=args.subject, body_preview=args.body_preview,
                    attachment_path=args.attachment, status=args.status,
                    application_id=args.app_id, notes=args.notes,
                )
                print(json.dumps(rec, indent=2, ensure_ascii=False))
                return 0
            if args.action == "update":
                if args.id is None:
                    raise ValueError("--id is required for outreach update")
                rec = update_outreach_status(conn, state_dir, outreach_id=args.id, status=args.status, note=args.notes)
                print(json.dumps(rec, indent=2, ensure_ascii=False))
                return 0
            q = "SELECT * FROM outreach_log WHERE 1=1"
            params = []
            if args.company:
                q += " AND company_norm LIKE ?"
                params.append(f"%{norm_key(args.company)}%")
            if args.recipient_email:
                q += " AND recipient_email_norm = ?"
                params.append(args.recipient_email.strip().lower())
            q += " ORDER BY id DESC"
            rows = [dict(r) for r in conn.execute(q, params).fetchall()]
            print(json.dumps({"count": len(rows), "outreach": rows}, indent=2, ensure_ascii=False))
            return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}), file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
