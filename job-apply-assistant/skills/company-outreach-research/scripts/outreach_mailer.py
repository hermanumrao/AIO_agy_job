#!/usr/bin/env python3
"""Grounded cold-email outreach preparer & visible-Chrome Gmail Compose launcher.

Zero-Credential Boundary:
- NEVER asks for, accepts, stores, logs, types, or processes Gmail passwords,
  app passwords, OTPs, cookies, or OAuth auth tokens.
- Reads sender_email dynamically from <state_dir>/profile.json (zero PII in plugin).
- Enforces:
  1. 14-day duplicate-contact cooldown & daily send cap (default 5/day) via tracker_cli.py
  2. Recipient email provenance guard (blocks unverified guessed addresses by default)
  3. Anti-AI-slop voice lint + anti-fabrication claim grounding against candidate facts
  4. Application-status truthfulness check (warns if body says "I applied" without applied status)
  5. Standards-compliant RFC-822 .eml MIME draft generation (with PDF resume attachment, chmod 0600)
  6. Visible persistent-Chrome Gmail Web Compose review handoff (user signs in manually in Chrome
     once, reviews pre-filled recipient/subject/body/attachment, and clicks Send).
"""

from __future__ import annotations

import argparse
import datetime as dt
import email.message
import json
import mimetypes
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parents[2]
AUDIT_CLI = PLUGIN_ROOT / "skills/resume-ats-tailor/scripts/resume_ats_audit.py"
TRACKER_CLI = PLUGIN_ROOT / "skills/job-tracker-pipeline/scripts/tracker_cli.py"
DEFAULT_STATE_DIR = Path.home() / ".local" / "share" / "job-apply-assistant"

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
CLAIMS_APPLIED_RE = re.compile(
    r"\b(i\s+(?:just\s+|recently\s+)?applied|submitted\s+my\s+application|sent\s+in\s+my\s+application)\b",
    re.I,
)
SAFE_PROVENANCES = frozenset({"verified_public", "company_careers_inbox", "user_supplied"})


def run_py(script: Path, args: list[str]) -> tuple[int, str, str]:
    res = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True, timeout=60)
    return res.returncode, res.stdout, res.stderr


def load_profile(state_dir: Path, profile_override: str = "") -> dict[str, Any]:
    p = Path(profile_override).expanduser() if profile_override else (state_dir / "profile.json")
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def resolve_sender_email(profile: dict[str, Any], explicit_sender: str = "") -> str:
    outreach_cfg = profile.get("outreach") if isinstance(profile.get("outreach"), dict) else {}
    sender = (explicit_sender or outreach_cfg.get("sender_email") or profile.get("email") or "").strip()
    if not sender or not EMAIL_RE.match(sender):
        raise ValueError(
            "Valid sender_email not configured. Set profile.json['outreach']['sender_email'] "
            "(or profile.json['email']) or pass --sender."
        )
    return sender


def build_gmail_compose_url(
    *,
    sender_email: str,
    to_email: str,
    subject: str,
    body: str,
    cc_email: str = "",
) -> str:
    params = {
        "view": "cm",
        "fs": "1",
        "tf": "1",
        "authuser": sender_email,
        "to": to_email,
        "su": subject,
        "body": body,
    }
    if cc_email.strip():
        params["cc"] = cc_email.strip()
    return "https://mail.google.com/mail/?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def write_eml_draft(
    *,
    dest_path: Path,
    sender_email: str,
    sender_name: str,
    to_email: str,
    to_name: str,
    subject: str,
    body: str,
    cc_email: str = "",
    attachment_path: Path | None = None,
) -> Path:
    msg = email.message.EmailMessage()
    msg["From"] = f"{sender_name} <{sender_email}>" if sender_name else sender_email
    msg["To"] = f"{to_name} <{to_email}>" if to_name else to_email
    if cc_email.strip():
        msg["Cc"] = cc_email.strip()
    msg["Subject"] = subject
    msg["Date"] = email.utils.format_datetime(dt.datetime.now(dt.timezone.utc))
    msg["X-Unsent"] = "1"
    msg.set_content(body, subtype="plain", charset="utf-8")

    if attachment_path and attachment_path.is_file():
        ctype, _ = mimetypes.guess_type(str(attachment_path))
        maintype, subtype = (ctype.split("/", 1) if ctype and "/" in ctype else ("application", "octet-stream"))
        msg.add_attachment(
            attachment_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=attachment_path.name,
        )

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_bytes(msg.as_bytes())
    os.chmod(dest_path, 0o600)
    return dest_path


def find_contacts_urls(company: str, role: str = "", team: str = "", domain: str = "") -> dict[str, Any]:
    """Generate zero-login public contact discovery URLs & web search queries (no login scraping)."""
    q_comp = urllib.parse.quote_plus(company)
    q_team = urllib.parse.quote_plus(" ".join(x for x in (company, team, "Engineering Manager") if x))
    q_rec = urllib.parse.quote_plus(" ".join(x for x in (company, "Technical Recruiter") if x))
    q_role = urllib.parse.quote_plus(" ".join(x for x in (company, role, "Hiring Manager") if x))
    dom = domain.strip().lower().removeprefix("https://").removeprefix("http://").split("/", 1)[0]
    search_queries = [
        f'"{company}" ("engineering manager" OR "head of engineering" OR "recruiter") "{role or "engineering"}"',
        f'site:{dom} (careers OR jobs OR team OR contact) "@{dom}"' if dom else f'"{company}" careers contact email',
        f'site:github.com "{company}" engineering',
    ]
    return {
        "company": company,
        "role": role,
        "linkedin_people_search_urls": {
            "engineering_managers": f"https://www.linkedin.com/search/results/people/?keywords={q_team}",
            "technical_recruiters": f"https://www.linkedin.com/search/results/people/?keywords={q_rec}",
            "role_hiring_managers": f"https://www.linkedin.com/search/results/people/?keywords={q_role}",
            "company_all_people": f"https://www.linkedin.com/search/results/people/?keywords={q_comp}",
        },
        "suggested_public_web_queries": search_queries,
        "note": "Open LinkedIn search links directly in your signed-in Chrome window; never scrape profiles behind login walls.",
    }


def prepare_outreach_batch(
    *,
    state_dir: Path,
    batch_path: Path,
    profile_override: str = "",
    sender_override: str = "",
    sources: list[Path] | None = None,
    allow_terms: list[str] | None = None,
    blocklist_terms: list[str] | None = None,
    allow_unverified: bool = False,
    max_words: int = 150,
) -> dict[str, Any]:
    profile = load_profile(state_dir, profile_override)
    sender_email = resolve_sender_email(profile, sender_override)
    sender_name = " ".join(x for x in (str(profile.get("first_name") or "").strip(), str(profile.get("last_name") or "").strip()) if x)
    outreach_cfg = profile.get("outreach") if isinstance(profile.get("outreach"), dict) else {}
    cooldown_days = int(outreach_cfg.get("cooldown_days") or 14)
    daily_cap = min(15, max(1, int(outreach_cfg.get("daily_send_cap") or 5)))

    raw_batch = json.loads(batch_path.read_text(encoding="utf-8"))
    items = raw_batch.get("messages") if isinstance(raw_batch, dict) else raw_batch
    if not isinstance(items, list):
        raise ValueError("Outreach batch JSON must be a list or {\"messages\": [...]}")

    eff_sources = list(sources or [])
    if not eff_sources:
        if profile.get("resume_path"):
            rp = Path(str(profile["resume_path"])).expanduser()
            if rp.is_file():
                eff_sources.append(rp)
        prof_file = Path(profile_override).expanduser() if profile_override else (state_dir / "profile.json")
        if prof_file.is_file():
            eff_sources.append(prof_file)

    drafts_dir = state_dir / "outreach" / "drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(state_dir / "outreach", 0o700)
    os.chmod(drafts_dir, 0o700)

    prepared: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    today_tag = dt.datetime.now(dt.timezone.utc).date().isoformat()

    for idx, item in enumerate(items, 1):
        company = str(item.get("company") or "").strip()
        role = str(item.get("role") or "").strip()
        to_email = str(item.get("recipient_email") or "").strip()
        to_name = str(item.get("recipient_name") or "").strip()
        to_title = str(item.get("recipient_title") or "").strip()
        provenance = str(item.get("email_provenance") or "unverified_pattern").strip()
        subject = str(item.get("subject") or "").strip()
        body = str(item.get("body") or "").strip()
        att_raw = str(item.get("attachment_path") or "").strip()
        att_path = Path(att_raw).expanduser() if att_raw else None

        errors: list[str] = []
        warnings: list[str] = []

        if not company:
            errors.append("Missing company")
        if not to_email or not EMAIL_RE.match(to_email):
            errors.append(f"Invalid recipient_email: {to_email!r}")
        if not subject:
            errors.append("Missing email subject")
        if not body:
            errors.append("Missing email body")
        if provenance not in SAFE_PROVENANCES and not allow_unverified:
            errors.append(
                f"Recipient email provenance is '{provenance}'. Verify from a public source or pass --allow-unverified after user confirmation."
            )
        if att_path is not None and not att_path.is_file():
            errors.append(f"Attachment file not found: {att_path}")

        # 1. Cooldown & daily send cap check via tracker_cli.py
        if to_email and EMAIL_RE.match(to_email):
            rc_c, out_c, _ = run_py(TRACKER_CLI, [
                "--state-dir", str(state_dir), "outreach", "can-contact",
                "--recipient-email", to_email,
                "--cooldown-days", str(cooldown_days),
                "--daily-cap", str(daily_cap),
            ])
            if rc_c == 0 and out_c.strip():
                cdata = json.loads(out_c)
                if not cdata.get("allowed"):
                    errors.extend(cdata.get("reasons") or ["Blocked by outreach cooldown/cap"])

        # 2. Truthful application-status check if email says "I applied"
        if company and CLAIMS_APPLIED_RE.search(body):
            rc_l, out_l, _ = run_py(TRACKER_CLI, ["--state-dir", str(state_dir), "list", "--company", company])
            if rc_l == 0 and out_l.strip():
                apps = json.loads(out_l).get("applications") or []
                if not any(a.get("status") in ("applied", "screen", "interview", "offer") for a in apps):
                    warnings.append(
                        f"Body claims 'I applied', but tracker.db has no confirmed 'applied' application for {company}. Verify before sending."
                    )

        # 3. Anti-AI-slop voice lint
        if body:
            rc_v, out_v, _ = run_py(AUDIT_CLI, [
                "lint-voice", "--text", f"{subject}\n\n{body}",
                "--doc-type", "outreach", "--max-words", str(max_words), "--strict",
            ])
            vdata = json.loads(out_v) if out_v.strip() else {"status": "FAIL"}
            if rc_v != 0:
                errors.append(f"lint-voice failed: {vdata.get('findings')}")
            elif vdata.get("status") == "WARN":
                warnings.append(f"lint-voice warnings: {vdata.get('findings')}")

        # 4. Grounding check against candidate facts
        if body and eff_sources:
            tmp_body = drafts_dir / f".tmp_check_{idx}.txt"
            tmp_body.write_text(f"{subject}\n\n{body}\n", encoding="utf-8")
            os.chmod(tmp_body, 0o600)
            try:
                vg_args = [
                    "verify-grounding", "--draft", str(tmp_body),
                    "--source", *[str(s) for s in eff_sources], "--strict",
                ]
                extra_allow = list(allow_terms or []) + [company, role, to_name, to_title]
                vg_args.extend(["--allow", *[a for a in extra_allow if a]])
                if blocklist_terms:
                    vg_args.extend(["--blocklist", *blocklist_terms])
                rc_g, out_g, _ = run_py(AUDIT_CLI, vg_args)
                gdata = json.loads(out_g) if out_g.strip() else {"status": "FAIL"}
                if rc_g != 0:
                    errors.append(f"verify-grounding failed: {gdata.get('violations')}")
            finally:
                tmp_body.unlink(missing_ok=True)

        if errors:
            blocked.append({
                "index": idx,
                "company": company,
                "role": role,
                "recipient_email": to_email,
                "provenance": provenance,
                "errors": errors,
                "warnings": warnings,
            })
            continue

        # 5. Write private RFC-822 .eml draft + Gmail Web Compose URL
        cc_email = str(item.get("cc_email") or outreach_cfg.get("cc_email") or "").strip()
        safe_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{today_tag}_{company}_{to_email.split('@', 1)[0]}")[:60]
        eml_path = write_eml_draft(
            dest_path=drafts_dir / f"{safe_slug}.eml",
            sender_email=sender_email,
            sender_name=sender_name,
            to_email=to_email,
            to_name=to_name,
            subject=subject,
            body=body,
            cc_email=cc_email,
            attachment_path=att_path,
        )
        gmail_url = build_gmail_compose_url(
            sender_email=sender_email,
            to_email=to_email,
            subject=subject,
            body=body,
            cc_email=cc_email,
        )

        # 6. Log drafted entry in tracker.db outreach_log
        rc_add, out_add, _ = run_py(TRACKER_CLI, [
            "--state-dir", str(state_dir), "outreach", "add",
            "--company", company, "--role", role,
            "--recipient-name", to_name, "--recipient-title", to_title,
            "--recipient-email", to_email, "--provenance", provenance,
            "--sender-email", sender_email, "--channel", "gmail_compose",
            "--subject", subject, "--body-preview", body[:350],
            "--attachment", str(att_path) if att_path else "",
            "--status", "drafted",
        ])
        outreach_id = json.loads(out_add).get("id") if rc_add == 0 and out_add.strip() else None

        prepared.append({
            "index": idx,
            "outreach_id": outreach_id,
            "company": company,
            "role": role,
            "recipient_name": to_name,
            "recipient_title": to_title,
            "recipient_email": to_email,
            "email_provenance": provenance,
            "sender_email": sender_email,
            "cc_email": cc_email,
            "subject": subject,
            "body": body,
            "attachment_path": str(att_path) if att_path else "",
            "eml_draft": str(eml_path),
            "gmail_compose_url": gmail_url,
            "warnings": warnings,
        })

    plan_out = {
        "status": "ready_for_approval" if prepared else "all_blocked",
        "sender_email": sender_email,
        "daily_cap": daily_cap,
        "cooldown_days": cooldown_days,
        "prepared_count": len(prepared),
        "blocked_count": len(blocked),
        "prepared": prepared,
        "blocked": blocked,
    }
    plan_file = state_dir / "outreach" / "prepared_outreach.json"
    plan_file.write_text(json.dumps(plan_out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(plan_file, 0o600)
    plan_out["plan_file"] = str(plan_file)
    return plan_out


def resolve_cdp_endpoint(cdp_url: str) -> str | None:
    """Resolve an explicit localhost CDP URL or Chrome 144+ DevToolsActivePort when cdp_url=='auto'."""
    raw = str(cdp_url or "").strip()
    if not raw:
        return None
    if raw.lower() == "auto":
        candidates = (
            Path.home() / ".config" / "google-chrome" / "DevToolsActivePort",
            Path.home() / ".config" / "google-chrome-beta" / "DevToolsActivePort",
            Path.home() / ".config" / "chromium" / "DevToolsActivePort",
        )
        for p in candidates:
            if p.is_file():
                lines = [ln.strip() for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
                if len(lines) >= 2 and lines[0].isdigit():
                    ws_path = lines[1] if lines[1].startswith("/") else "/" + lines[1]
                    return f"ws://127.0.0.1:{lines[0]}{ws_path}"
        return None
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme in ("http", "https", "ws", "wss") and parsed.hostname in ("127.0.0.1", "localhost"):
        return raw
    raise ValueError(f"Unsupported --cdp-url (only localhost/127.0.0.1 or 'auto' allowed): {cdp_url!r}")


def open_gmail_compose_review(
    *,
    state_dir: Path,
    plan_path: Path,
    mode: str = "review",
    profile_dir: str = "",
    cdp_url: str = "",
    max_tabs: int = 3,
    poll_seconds: int = 5,
    timeout_seconds: int = 900,
    validate_only: bool = False,
) -> dict[str, Any]:
    """Open user-approved outreach drafts in visible Chrome Gmail Compose (human clicks Send)."""
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    sender_email = str(plan.get("sender_email") or "")
    prepared = plan.get("prepared") or []
    if not prepared:
        return {"status": "empty", "opened": 0, "results": []}

    prof_dir = Path(profile_dir).expanduser() if profile_dir else (state_dir / "chrome-profile")
    prof_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(prof_dir, 0o700)

    if validate_only:
        return {
            "status": "ready",
            "mode": mode,
            "sender_email": sender_email,
            "profile_dir": str(prof_dir),
            "draft_count": len(prepared),
            "recipients": [m["recipient_email"] for m in prepared],
        }

    # Mode 1: Zero-Playwright regular Chrome URL launcher
    if mode == "open-urls":
        chrome_bin = next(
            (c for c in ("/opt/google/chrome/chrome", "/usr/bin/google-chrome-stable", "/usr/bin/google-chrome") if os.access(c, os.X_OK)),
            shutil.which("google-chrome") or "",
        )
        if not chrome_bin:
            raise RuntimeError("Google Chrome binary not found for --mode open-urls")
        results = []
        for msg in prepared[:max_tabs]:
            subprocess.Popen([chrome_bin, msg["gmail_compose_url"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if msg.get("outreach_id"):
                run_py(TRACKER_CLI, [
                    "--state-dir", str(state_dir), "outreach", "update",
                    "--id", str(msg["outreach_id"]), "--status", "opened_in_gmail",
                    "--notes", "Opened in regular Chrome Gmail Compose for user review",
                ])
            results.append({"outreach_id": msg.get("outreach_id"), "to": msg["recipient_email"], "status": "opened_in_gmail"})
        return {"status": "opened_in_regular_chrome", "results": results}

    # Mode 2: Persistent visible Chrome via Playwright (manual Gmail sign-in if needed, auto-attach PDF, user clicks Send)
    from playwright.sync_api import sync_playwright

    stop_event = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
    signal.signal(signal.SIGINT, lambda *_: stop_event.set())
    results: list[dict[str, Any]] = []

    with sync_playwright() as pw:
        browser_cdp = None
        if cdp_url:
            endpoint = resolve_cdp_endpoint(cdp_url)
            if not endpoint:
                raise RuntimeError(
                    "Normal Chrome remote debugging is not active yet. Open chrome://inspect/#remote-debugging "
                    "in your normal Chrome browser and enable 'Allow remote debugging for this browser instance'."
                )
            browser_cdp = pw.chromium.connect_over_cdp(endpoint, is_local=True, slow_mo=60)
            context = browser_cdp.contexts[0] if browser_cdp.contexts else browser_cdp.new_context()
        else:
            context = pw.chromium.launch_persistent_context(
                user_data_dir=str(prof_dir),
                channel="chrome",
                headless=False,
                slow_mo=60,
                no_viewport=True,
                args=["--ozone-platform-hint=auto", "--start-maximized"],
            )
        # Step 1: Ensure user is signed into Gmail manually in this visible Chrome profile
        inbox = context.new_page()
        inbox.goto(f"https://mail.google.com/mail/?authuser={urllib.parse.quote(sender_email)}", wait_until="domcontentloaded", timeout=60000)
        inbox.wait_for_timeout(2000)

        if "accounts.google.com" in inbox.url.lower():
            print(
                "GMAIL_LOGIN_HANDOFF:"
                + json.dumps({
                    "sender_email": sender_email,
                    "url": inbox.url,
                    "instruction": f"Sign into {sender_email} directly in the visible Chrome window. Waiting passively without touching passwords or 2FA.",
                }),
                flush=True,
            )
            login_deadline = time.monotonic() + timeout_seconds
            while not stop_event.is_set() and time.monotonic() < login_deadline and not inbox.is_closed():
                if "mail.google.com" in inbox.url.lower() and "accounts.google.com" not in inbox.url.lower():
                    break
                inbox.wait_for_timeout(1500)

        # Step 2: Open approved Gmail Compose drafts in bounded batches (user reviews & clicks Send)
        for start in range(0, len(prepared), max(1, max_tabs)):
            if stop_event.is_set():
                break
            chunk = prepared[start : start + max(1, max_tabs)]
            active = []
            for msg in chunk:
                page = context.new_page()
                page.goto(msg["gmail_compose_url"], wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
                attached = False
                att_str = msg.get("attachment_path") or ""
                if att_str and Path(att_str).is_file():
                    try:
                        finput = page.locator('input[type="file"][name="Filedata"], input[type="file"]').first
                        if finput.count() > 0:
                            finput.set_input_files(att_str)
                            page.wait_for_timeout(2000)
                            attached = True
                    except Exception:
                        attached = False
                if msg.get("outreach_id"):
                    run_py(TRACKER_CLI, [
                        "--state-dir", str(state_dir), "outreach", "update",
                        "--id", str(msg["outreach_id"]), "--status", "opened_in_gmail",
                        "--notes", f"Opened Gmail compose (attached={attached})",
                    ])
                active.append((page, msg, attached))

            print(
                "READY_FOR_USER_SEND:"
                + json.dumps([
                    {
                        "outreach_id": m.get("outreach_id"),
                        "to": m["recipient_email"],
                        "subject": m["subject"],
                        "attached_pdf": att,
                        "manual_attachment_if_needed": m.get("attachment_path") if not att else "",
                    }
                    for _, m, att in active
                ], ensure_ascii=False),
                flush=True,
            )

            deadline = time.monotonic() + timeout_seconds
            remaining = list(active)
            while remaining and not stop_event.is_set() and time.monotonic() < deadline:
                for _ in range(max(1, poll_seconds)):
                    if stop_event.is_set():
                        break
                    try:
                        remaining[0][0].wait_for_timeout(1000)
                    except Exception:
                        break
                next_rem = []
                for page, msg, att in remaining:
                    if page.is_closed():
                        results.append({"outreach_id": msg.get("outreach_id"), "to": msg["recipient_email"], "status": "closed_by_user"})
                        continue
                    try:
                        txt = (page.locator("body").inner_text(timeout=3000) or "").lower()
                    except Exception:
                        next_rem.append((page, msg, att))
                        continue
                    if "message sent" in txt:
                        if msg.get("outreach_id"):
                            run_py(TRACKER_CLI, [
                                "--state-dir", str(state_dir), "outreach", "update",
                                "--id", str(msg["outreach_id"]), "--status", "sent_confirmed",
                                "--notes", "User confirmed Send in Gmail",
                            ])
                        results.append({"outreach_id": msg.get("outreach_id"), "to": msg["recipient_email"], "status": "sent_confirmed"})
                        try:
                            page.wait_for_timeout(1500)
                            page.close()
                        except Exception:
                            pass
                    else:
                        next_rem.append((page, msg, att))
                remaining = next_rem

            for page, msg, _ in remaining:
                results.append({"outreach_id": msg.get("outreach_id"), "to": msg["recipient_email"], "status": "left_open_for_user"})
                try:
                    if not page.is_closed():
                        page.close()
                except Exception:
                    pass

        if browser_cdp is not None:
            try:
                if not inbox.is_closed():
                    inbox.close()
            except Exception:
                pass
            browser_cdp.close()
        else:
            context.close()

    return {"status": "complete", "sender_email": sender_email, "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description="Grounded cold-email outreach preparer & Gmail Compose review launcher.")
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR))
    sub = parser.add_subparsers(dest="command", required=True)

    p_find = sub.add_parser("find-contacts-urls", help="Generate zero-login LinkedIn people-search & web search URLs.")
    p_find.add_argument("--company", required=True)
    p_find.add_argument("--role", default="")
    p_find.add_argument("--team", default="")
    p_find.add_argument("--domain", default="")

    p_prep = sub.add_parser("prepare", help="Audit, verify cooldown/provenance, and build .eml + Gmail Compose outreach drafts.")
    p_prep.add_argument("--batch", required=True, help="JSON file with outreach messages.")
    p_prep.add_argument("--profile", default="", help="Optional profile.json path.")
    p_prep.add_argument("--sender", default="", help="Optional sender email override (defaults to profile.json).")
    p_prep.add_argument("--source", nargs="*", default=[], help="Ground-truth source files for verify-grounding.")
    p_prep.add_argument("--allow", nargs="*", default=[], help="Extra allowed terms.")
    p_prep.add_argument("--blocklist", nargs="*", default=[], help="Confidential blocklisted terms.")
    p_prep.add_argument("--allow-unverified", action="store_true", help="Allow unverified_pattern recipient emails after explicit user confirmation.")
    p_prep.add_argument("--max-words", type=int, default=150)
    p_prep.add_argument("--strict", action="store_true", help="Exit 1 if any message is blocked.")

    p_open = sub.add_parser("open-gmail", help="Open user-approved outreach drafts in visible Chrome Gmail Compose.")
    p_open.add_argument("--plan", required=True, help="Path to prepared_outreach.json from 'prepare'.")
    p_open.add_argument("--confirm-approved", action="store_true", help="Required flag affirming the user reviewed and approved the drafts.")
    p_open.add_argument("--mode", choices=("review", "open-urls"), default="review")
    p_open.add_argument("--profile-dir", default="", help="Persistent Chrome profile dir (default: <state_dir>/chrome-profile).")
    p_open.add_argument("--cdp-url", default="", help="Attach directly to your normal Chrome via CDP ('auto' reads chrome://inspect/#remote-debugging DevToolsActivePort, or http://127.0.0.1:9222).")
    p_open.add_argument("--max-tabs", type=int, default=3)
    p_open.add_argument("--poll-seconds", type=int, default=5)
    p_open.add_argument("--timeout-seconds", type=int, default=900)
    p_open.add_argument("--validate-only", action="store_true")

    args = parser.parse_args()
    state_dir = Path(args.state_dir).expanduser()

    try:
        if args.command == "find-contacts-urls":
            print(json.dumps(find_contacts_urls(args.company, args.role, args.team, args.domain), indent=2))
            return 0

        if args.command == "prepare":
            res = prepare_outreach_batch(
                state_dir=state_dir,
                batch_path=Path(args.batch).expanduser(),
                profile_override=args.profile,
                sender_override=args.sender,
                sources=[Path(s).expanduser() for s in args.source],
                allow_terms=args.allow,
                blocklist_terms=args.blocklist,
                allow_unverified=args.allow_unverified,
                max_words=args.max_words,
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 1 if (args.strict and res["blocked_count"] > 0) else 0

        if args.command == "open-gmail":
            if not args.validate_only and not args.confirm_approved:
                raise ValueError(
                    "Human approval gate: show prepared drafts to the user first, then pass --confirm-approved."
                )
            res = open_gmail_compose_review(
                state_dir=state_dir,
                plan_path=Path(args.plan).expanduser(),
                mode=args.mode,
                profile_dir=args.profile_dir,
                cdp_url=args.cdp_url,
                max_tabs=args.max_tabs,
                poll_seconds=args.poll_seconds,
                timeout_seconds=args.timeout_seconds,
                validate_only=args.validate_only,
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
