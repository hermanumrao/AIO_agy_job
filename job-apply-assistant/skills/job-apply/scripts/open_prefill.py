#!/usr/bin/env python3
"""Single-browser Playwright pre-filler for verified ATS job application plans.

Enforces drafted word/character limits, placeholder-leak checks, and split-consent
guardrails before launching Chrome; skips hidden honeypot fields; performs post-fill
DOM read-back verification (catching ATS resume-parser overwrites); captures a
full-page final filled screenshot per job; and NEVER interacts with, retries past,
spoofs around, or bypasses CAPTCHAs, OTP/email security codes, or automated-browser
restrictions (zero stealth flags).
"""

from __future__ import annotations

import argparse
import json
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

DEFAULT_CHROME_PROFILE_DIR = Path.home() / ".local" / "share" / "job-apply-assistant" / "chrome-profile"


def resolve_cdp_endpoint(cdp_url: str, active_port_paths: list[Path] | None = None) -> str | None:
    """Resolve an explicit localhost CDP URL or Chrome 144+ DevToolsActivePort when cdp_url=='auto'."""
    raw = str(cdp_url or "").strip()
    if not raw:
        return None
    if raw.lower() == "auto":
        candidates = active_port_paths or [
            Path.home() / ".config" / "google-chrome" / "DevToolsActivePort",
            Path.home() / ".config" / "google-chrome-beta" / "DevToolsActivePort",
            Path.home() / ".config" / "chromium" / "DevToolsActivePort",
        ]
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


def wait_for_cdp_endpoint(cdp_url: str, timeout_seconds: int, stop_event: threading.Event) -> str | None:
    """Wait passively for Chrome's official chrome://inspect/#remote-debugging DevToolsActivePort."""
    ep = resolve_cdp_endpoint(cdp_url)
    if ep:
        return ep
    print(
        "ENABLE_NORMAL_CHROME_DEBUG:"
        + json.dumps({
            "instruction": (
                "In your normal Google Chrome window, open chrome://inspect/#remote-debugging "
                "and check 'Allow remote debugging for this browser instance' (then click Allow if Chrome prompts). "
                "Waiting passively without touching any credentials or launching a separate window."
            ),
            "timeout_seconds": timeout_seconds,
        }, ensure_ascii=False),
        flush=True,
    )
    deadline = time.monotonic() + timeout_seconds
    while not stop_event.is_set() and time.monotonic() < deadline:
        time.sleep(2)
        ep = resolve_cdp_endpoint(cdp_url)
        if ep:
            return ep
    return None

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_VALIDATION_FAILED = 2
EXIT_BLOCKED_GATE = 3

CONFIRM_PHRASES = (
    "your application was successfully submitted",
    "your application has been submitted",
    "application has been submitted",
    "application submitted",
    "your application has been received",
    "we have received your application",
    "we received your application",
    "application received",
    "thank you for applying",
    "thanks for applying",
    "thank you for submitting",
    "thank you for your interest",
    "successfully applied",
)

GATE_PHRASES = (
    "security code",
    "verification code",
    "enter the 8-character code",
    "enter the code",
    "verify you are human",
    "confirm you are human",
    "checking your browser",
    "flagged as spam",
    "problem verifying this submission with captcha",
    "recaptcha failed",
    "captcha failed",
    "access the application from a different browser",
)

UNAVAILABLE_PHRASES = (
    "this job is no longer open",
    "no longer accepting applications",
    "position has been filled",
    "position has been closed",
    "job posting has expired",
    "job not found",
)

# Split-consent guardrail: flag optional/high-impact consents so the human reviews them.
SENSITIVE_CONSENT_RE = re.compile(
    r"\b(arbitration|waive\s+class\s+action|marketing|promotional|texting|sms|whatsapp|"
    r"background\s+check|credit\s+report|ai\s+video|interview\s+recording|biometric|"
    r"felony|criminal\s+history|non[- ]?compete)\b",
    re.I,
)

# Placeholder / ungrounded-token leak detector before form fill.
PLACEHOLDER_LEAK_RE = re.compile(
    r"(\[\s*(?:TBD|TODO|DATA\s+NEEDED|TO_CONFIRM|INSERT|COMPANY|ROLE|YOUR\s+\w+)\s*\]|"
    r"\{\{[^}]+\}\}|\bXX%|\bexample\.com\b)",
    re.I,
)


def validate_limits(job: dict[str, Any]) -> list[str]:
    """Validate word/char limits (whitespace + hyphen-split) and placeholder leaks."""
    errors: list[str] = []
    for action in job.get("actions", []):
        kind = action.get("kind")
        label = action.get("label") or action.get("selector") or action.get("suffix") or "field"
        if kind not in ("fill", "textarea"):
            continue
        value = str(action.get("value", ""))
        max_words = action.get("max_words")
        max_chars = action.get("max_chars")
        if max_words is not None:
            ws_words = len(value.split())
            hyphen_words = len(re.findall(r"[^\s\-—–]+", value))
            if ws_words > max_words or hyphen_words > max_words:
                errors.append(
                    f"{label}: {ws_words} whitespace / {hyphen_words} hyphen-split words exceeds max_words={max_words}"
                )
        if max_chars is not None and len(value) > max_chars:
            errors.append(f"{label}: {len(value)} chars exceeds max_chars={max_chars}")
        if PLACEHOLDER_LEAK_RE.search(value):
            errors.append(f"{label}: unresolved placeholder token detected in value")
    return errors


def audit_sensitive_consents(job: dict[str, Any]) -> list[str]:
    """Warn if plan actions auto-check sensitive consents (arbitration/marketing/SMS/recording)."""
    warnings: list[str] = []
    for action in job.get("actions", []):
        if action.get("kind") in ("checkbox", "checkbox_suffix", "radio_suffix"):
            label = f"{action.get('label', '')} {action.get('selector', '')} {action.get('suffix', '')}"
            if SENSITIVE_CONSENT_RE.search(label):
                warnings.append(
                    f"Sensitive consent/attestation auto-check flagged for human review: {action.get('label') or label.strip()}"
                )
    return warnings


def validate_plan_job(job: dict[str, Any], default_resume: Path | None = None) -> dict[str, Any]:
    """Full deterministic pre-flight validation of one batch_plan job entry (including per-job docs)."""
    errors: list[str] = []
    for req_key in ("company", "role", "slug", "application_url"):
        if not job.get(req_key):
            errors.append(f"Missing required job key: {req_key}")
    url = str(job.get("application_url") or "")
    if url and not (url.startswith("http://") or url.startswith("https://")):
        errors.append(f"Invalid application_url scheme: {url!r}")
    errors.extend(validate_limits(job))

    # Validate per-job tailored resume / cover letter / extra attachment overrides
    job_resume_raw = job.get("resume_path")
    effective_resume = Path(str(job_resume_raw)).expanduser() if job_resume_raw else default_resume
    if effective_resume is not None and not effective_resume.is_file():
        errors.append(f"Job resume file not found: {effective_resume}")
    if job.get("cover_letter_path"):
        cl_p = Path(str(job["cover_letter_path"])).expanduser()
        if not cl_p.is_file():
            errors.append(f"Job cover letter file not found: {cl_p}")
    for extra in job.get("extra_attachments") or []:
        if isinstance(extra, dict) and extra.get("path"):
            ep = Path(str(extra["path"])).expanduser()
            if not ep.is_file():
                errors.append(f"Extra attachment file not found: {ep}")

    for action in job.get("actions", []):
        kind = action.get("kind")
        if kind not in ("fill", "textarea", "file", "radio_suffix", "checkbox_suffix", "checkbox", "select", "combobox"):
            errors.append(f"Unsupported action kind: {kind!r}")
        if kind == "file":
            fpath = Path(str(action.get("path", ""))).expanduser()
            if not fpath.is_file():
                errors.append(f"Attachment file not found: {fpath}")
        # Never allow automated filling of password inputs!
        if kind in ("fill", "textarea") and "password" in str(action.get("selector", "")).lower():
            errors.append("Zero-Credential Boundary: password inputs must never be filled via batch_plan; use --mode portal-auth manual handoff.")

    consent_warnings = audit_sensitive_consents(job)
    return {
        "slug": job.get("slug", ""),
        "company": job.get("company", ""),
        "role": job.get("role", ""),
        "ats_mode": job.get("ats_mode", "playwright"),
        "resume_path": str(effective_resume) if effective_resume else "",
        "cover_letter_path": str(job.get("cover_letter_path") or ""),
        "valid": len(errors) == 0,
        "errors": errors,
        "consent_warnings": consent_warnings,
        "action_count": len(job.get("actions", [])),
    }


def detect_gate(page: Any) -> str | None:
    captcha_src = page.evaluate("""() => {
        const frames = [...document.querySelectorAll(
            'iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], iframe[src*="cloudflare"], iframe[src*="arkoselabs"]'
        )];
        for (const f of frames) {
            const src = f.getAttribute('src') || '';
            if (src.includes('recaptcha') && !src.includes('bframe')) continue;
            const st = window.getComputedStyle(f);
            const r = f.getBoundingClientRect();
            if (st.visibility !== 'hidden' && st.display !== 'none' && r.width > 80 && r.height > 40) {
                const parent = f.closest('div[style*="visibility"], div[style*="opacity"]');
                if (!parent) return src;
                const ps = window.getComputedStyle(parent);
                if (ps.visibility !== 'hidden' && ps.display !== 'none' && parseFloat(ps.opacity || '1') > 0) {
                    return src;
                }
            }
        }
        return null;
    }""")
    if captcha_src:
        return f"captcha_challenge ({captcha_src.split('?', 1)[0]})"
    body_l = (page.locator("body").inner_text(timeout=5000) or "").lower()
    for phrase in GATE_PHRASES:
        if phrase in body_l:
            return f"verification_gate ({phrase})"
    return None


def detect_unavailable(body_text: str) -> str | None:
    low = (body_text or "").lower()
    for phrase in UNAVAILABLE_PHRASES:
        if phrase in low:
            return phrase
    return None


def is_confirmed(body_text: str) -> bool:
    low = body_text.lower()
    if any(phrase in low for phrase in GATE_PHRASES):
        return False
    return any(phrase in low for phrase in CONFIRM_PHRASES)


def _is_hidden_or_honeypot(locator: Any) -> bool:
    """Detect hidden/zero-size honeypot inputs so we never fill anti-bot trap fields."""
    try:
        return bool(locator.evaluate("""el => {
            if (el.type === 'hidden') return true;
            if (el.getAttribute('aria-hidden') === 'true') return true;
            const st = window.getComputedStyle(el);
            if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return true;
            const r = el.getBoundingClientRect();
            return (r.width === 0 && r.height === 0);
        }"""))
    except Exception:
        return False


def select_combobox(page: Any, action: dict[str, Any]) -> tuple[str | None, list[str]]:
    base = page.locator(action["selector"])
    if base.count() == 0 and action.get("label"):
        container = page.locator('.ashby-application-form-field-entry, fieldset, [class*="fieldEntry"]').filter(
            has_text=action["label"]
        ).first
        if container.count() > 0:
            base = container.locator('input:not([type="hidden"]):not([type="file"])')
    inp = base.first
    inp.scroll_into_view_if_needed()
    inp.click()
    inp.fill(action["query"])
    page.wait_for_timeout(1200)
    opts = page.locator('[role="option"]:visible')
    texts = [opts.nth(i).inner_text().strip() for i in range(min(opts.count(), 25))]
    needle = action["match"].lower()
    mode = action.get("match_mode", "prefix")
    for idx, text in enumerate(texts):
        cand = text.lower()
        hit = (
            cand == needle
            if mode == "exact"
            else cand.startswith(needle)
            if mode == "prefix"
            else needle in cand
        )
        if hit:
            opts.nth(idx).click()
            page.wait_for_timeout(300)
            return text, texts[:6]
    page.keyboard.press("Escape")
    return None, texts[:6]


def fill_job_page(
    page: Any,
    job: dict[str, Any],
    resume_path: Path,
    shot_path: Path,
    preserve_existing_global: bool = False,
) -> tuple[bool, dict[str, Any]]:
    meta: dict[str, Any] = {
        "comboboxes": {},
        "checked": [],
        "skipped_honeypots": [],
        "preserved_existing": [],
        "readback_diffs": [],
        "consent_warnings": audit_sensitive_consents(job),
    }
    page.goto(job["application_url"], wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2000)

    try:
        body_now = page.locator("body").inner_text(timeout=4000)
        unavail = detect_unavailable(body_now)
        if unavail:
            meta["error"] = f"Posting appears closed/unavailable ({unavail})"
            return False, meta
    except Exception:
        pass

    effective_resume = Path(str(job["resume_path"])).expanduser() if job.get("resume_path") else resume_path
    resume_sel = job.get("resume_selector")
    if resume_sel:
        rloc = page.locator(resume_sel)
        if rloc.count() == 0:
            rloc = page.locator('.ashby-application-form-field-entry, fieldset, [class*="fieldEntry"]').filter(
                has_text=re.compile(r"\bResume\b", re.I)
            ).locator('input[type="file"]')
        rloc.first.set_input_files(str(effective_resume))
        page.get_by_text(effective_resume.name, exact=False).first.wait_for(timeout=30000)
        page.wait_for_timeout(1000)

    if job.get("cover_letter_path") and job.get("cover_letter_selector"):
        cl_path = Path(str(job["cover_letter_path"])).expanduser()
        cloc = page.locator(job["cover_letter_selector"])
        if cloc.count() == 0:
            cloc = page.locator('.ashby-application-form-field-entry, fieldset, [class*="fieldEntry"]').filter(
                has_text=re.compile(r"\bCover\s*Letter\b", re.I)
            ).locator('input[type="file"]')
        cloc.first.set_input_files(str(cl_path))
        page.get_by_text(cl_path.name, exact=False).first.wait_for(timeout=30000)
        page.wait_for_timeout(800)

    for extra in job.get("extra_attachments") or []:
        if isinstance(extra, dict) and extra.get("path") and extra.get("selector"):
            ep = Path(str(extra["path"])).expanduser()
            page.locator(extra["selector"]).first.set_input_files(str(ep))
            page.get_by_text(ep.name, exact=False).first.wait_for(timeout=30000)
            page.wait_for_timeout(600)

    expected_text_fields: list[tuple[str, str, str]] = []

    for action in job.get("actions", []):
        kind = action["kind"]
        label = action.get("label") or action.get("selector") or action.get("suffix") or kind
        preserve = bool(action.get("preserve_existing", preserve_existing_global))
        if kind in ("fill", "textarea"):
            if action.get("structured_education") and action.get("label"):
                container = page.locator('.ashby-application-form-field-entry, fieldset, [class*="fieldEntry"]').filter(
                    has_text=action["label"]
                ).first
                if container.count() > 0:
                    existing_inps = container.locator('input:not([type="hidden"]):not([type="file"])')
                    if existing_inps.count() == 0:
                        add_btn = container.get_by_role("button", name=re.compile(r"add", re.I))
                        if add_btn.count() > 0:
                            add_btn.first.scroll_into_view_if_needed()
                            add_btn.first.click()
                            page.wait_for_timeout(500)
                    edu = action["structured_education"]
                    filled_fields = []
                    for sub_key, sub_pat in (
                        ("school", r"\bschool\b|institution|university"),
                        ("degree", r"\bdegree\b"),
                        ("field", r"field\s*of\s*study|\bfield\b|major"),
                        ("start_date", r"start"),
                        ("end_date", r"end"),
                    ):
                        val = str(edu.get(sub_key) or "").strip()
                        if not val:
                            continue
                        inp = container.locator(
                            f'input[placeholder*="{sub_key}" i], input[aria-label*="{sub_key}" i], input[name*="{sub_key}" i]'
                        )
                        if inp.count() == 0:
                            sub_lbl = container.locator("label").filter(has_text=re.compile(sub_pat, re.I)).first
                            if sub_lbl.count() > 0:
                                fid = sub_lbl.get_attribute("for")
                                if fid:
                                    inp = page.locator(f'[id="{fid}"]')
                                else:
                                    inp = sub_lbl.locator("..").locator('input:not([type="hidden"])')
                        if inp.count() > 0:
                            el = inp.first
                            el.scroll_into_view_if_needed()
                            tag = el.evaluate("e => e.tagName.toLowerCase()")
                            if tag in ("input", "textarea"):
                                el.fill(val)
                                page.wait_for_timeout(300)
                                opt = page.locator('[role="option"]:visible').first
                                if opt.count() > 0:
                                    try:
                                        opt.click()
                                    except Exception:
                                        pass
                                filled_fields.append(sub_key)
                            elif tag == "select":
                                try:
                                    el.select_option(label=val)
                                except Exception:
                                    try:
                                        el.select_option(value=val)
                                    except Exception:
                                        pass
                                filled_fields.append(sub_key)
                            else:
                                # Ashby horizontal Month + Year wrapper div (e.g. _systemfield_education_history-startDate)
                                parts = [p for p in re.split(r"[\s/\-]+", val) if p]
                                month_map = {
                                    "01": "January", "1": "January", "jan": "January",
                                    "02": "February", "2": "February", "feb": "February",
                                    "03": "March", "3": "March", "mar": "March",
                                    "04": "April", "4": "April", "apr": "April",
                                    "05": "May", "5": "May", "may": "May",
                                    "06": "June", "6": "June", "jun": "June",
                                    "07": "July", "7": "July", "jul": "July",
                                    "08": "August", "8": "August", "aug": "August",
                                    "09": "September", "9": "September", "sep": "September",
                                    "10": "October", "oct": "October",
                                    "11": "November", "nov": "November",
                                    "12": "December", "dec": "December",
                                }
                                month_val = month_map.get(parts[0].lower(), parts[0]) if parts else ""
                                year_val = next((p for p in parts if re.fullmatch(r"\d{4}", p)), "")
                                child_selects = el.locator("select")
                                child_inputs = el.locator('input:not([type="hidden"])')
                                try:
                                    if child_selects.count() >= 2 and month_val and year_val:
                                        try:
                                            child_selects.nth(0).select_option(label=month_val)
                                        except Exception:
                                            child_selects.nth(0).select_option(index=int(parts[0]) if parts[0].isdigit() else 1)
                                        try:
                                            child_selects.nth(1).select_option(label=year_val)
                                        except Exception:
                                            child_selects.nth(1).select_option(value=year_val)
                                        filled_fields.append(sub_key)
                                    elif child_selects.count() == 1 and child_inputs.count() >= 1:
                                        if month_val:
                                            try:
                                                child_selects.first.select_option(label=month_val)
                                            except Exception:
                                                pass
                                        if year_val:
                                            child_inputs.first.fill(year_val)
                                        filled_fields.append(sub_key)
                                    elif child_inputs.count() >= 2 and month_val and year_val:
                                        child_inputs.nth(0).click()
                                        child_inputs.nth(0).fill(month_val)
                                        page.wait_for_timeout(300)
                                        opt = page.locator('[role="option"]:visible').first
                                        if opt.count() > 0:
                                            opt.click()
                                        child_inputs.nth(1).click()
                                        child_inputs.nth(1).fill(year_val)
                                        page.wait_for_timeout(300)
                                        opt2 = page.locator('[role="option"]:visible').first
                                        if opt2.count() > 0:
                                            opt2.click()
                                        filled_fields.append(sub_key)
                                    elif child_inputs.count() == 1:
                                        child_inputs.first.fill(val)
                                        filled_fields.append(sub_key)
                                except Exception:
                                    pass
                    if filled_fields:
                        meta["checked"].append({"label": label, "structured_education": filled_fields})
                        continue
            base_loc = page.locator(action["selector"])
            used_fallback = False
            if base_loc.count() == 0 and action.get("label"):
                container = page.locator('.ashby-application-form-field-entry, fieldset, [class*="fieldEntry"]').filter(
                    has_text=action["label"]
                ).first
                if container.count() > 0:
                    cand = container.locator('input:not([type="hidden"]):not([type="file"]), textarea')
                    if cand.count() > 0:
                        base_loc = cand
                        used_fallback = True
            loc = base_loc.first
            if _is_hidden_or_honeypot(loc):
                meta["skipped_honeypots"].append(label)
                continue
            loc.scroll_into_view_if_needed()
            if preserve:
                try:
                    existing_val = (loc.input_value(timeout=2000) or "").strip()
                    if existing_val:
                        meta["preserved_existing"].append({"label": label, "existing": existing_val[:120]})
                        continue
                except Exception:
                    pass
            target_val = str(action["value"])
            loc.fill(target_val)
            if not used_fallback:
                expected_text_fields.append((label, action["selector"], target_val))
        elif kind in ("radio_suffix", "checkbox_suffix"):
            loc = page.locator(f'input[id$="{action["suffix"]}"]')
            if loc.count() > 0:
                loc.first.scroll_into_view_if_needed()
                loc.first.check()
                meta["checked"].append({"label": label, "checked": loc.first.is_checked()})
            elif action.get("choice") and action.get("label"):
                # Ashby Boolean / radio groups often render <button>Yes</button><button>No</button> inside field entry
                container = page.locator('.ashby-application-form-field-entry, fieldset, [class*="fieldEntry"]').filter(
                    has_text=action["label"]
                ).first
                container.scroll_into_view_if_needed()
                btn = container.get_by_role("button", name=str(action["choice"]), exact=True)
                if btn.count() > 0:
                    btn.first.click()
                    meta["checked"].append({"label": label, "choice": action["choice"], "checked": True})
                else:
                    lbl_opt = container.get_by_text(str(action["choice"]), exact=True).first
                    lbl_opt.click()
                    meta["checked"].append({"label": label, "choice": action["choice"], "checked": True})
            else:
                meta["error"] = f"Could not locate radio/checkbox for {label} (suffix={action.get('suffix')})"
                return False, meta
        elif kind == "checkbox":
            loc = page.locator(action["selector"]).first
            loc.scroll_into_view_if_needed()
            loc.check()
            meta["checked"].append({"label": label, "checked": loc.is_checked()})
        elif kind == "select":
            target = str(action["label_or_value"])
            loc = page.locator(action["selector"])
            if loc.count() > 0 and (loc.first.evaluate("el => el.tagName.toLowerCase()") == "select"):
                loc.first.scroll_into_view_if_needed()
                try:
                    loc.first.select_option(label=target)
                except Exception:
                    loc.first.select_option(value=target)
            elif action.get("label"):
                # Ashby / React-Select custom dropdown or radio list fallback
                container = page.locator('.ashby-application-form-field-entry, fieldset, [class*="fieldEntry"]').filter(
                    has_text=action["label"]
                ).first
                container.scroll_into_view_if_needed()
                cb = container.locator('input[role="combobox"], input[type="text"], button[aria-haspopup]').first
                if cb.count() > 0:
                    cb.click()
                    try:
                        cb.fill(target)
                    except Exception:
                        pass
                    page.wait_for_timeout(800)
                    opt = page.locator('[role="option"]:visible').filter(has_text=target).first
                    if opt.count() > 0:
                        opt.click()
                    else:
                        page.get_by_text(target, exact=True).first.click()
                else:
                    container.get_by_text(target, exact=True).first.click()
                meta["checked"].append({"label": label, "selected": target})
            else:
                meta["error"] = f"Select control not found for {label} ({action['selector']})"
                return False, meta
        elif kind == "file":
            fpath = Path(action["path"]).expanduser()
            page.locator(action["selector"]).first.set_input_files(str(fpath))
            page.get_by_text(fpath.name, exact=False).first.wait_for(timeout=30000)
            page.wait_for_timeout(800)
        elif kind == "combobox":
            chosen, sample = select_combobox(page, action)
            meta["comboboxes"][label] = {"chosen": chosen, "sample": sample}
            if chosen is None and action.get("required"):
                meta["error"] = f"Required combobox option not matched for {label} (sample={sample})"
                return False, meta
        else:
            meta["error"] = f"Unsupported action kind: {kind}"
            return False, meta

    # Post-fill DOM read-back verification (catches ATS autofill overwrites or silent truncation).
    page.wait_for_timeout(300)
    for label, selector, expected in expected_text_fields:
        try:
            observed = page.locator(selector).first.input_value(timeout=2000)
            if observed.strip() != expected.strip():
                meta["readback_diffs"].append({
                    "label": label,
                    "expected": expected[:120],
                    "observed": observed[:120],
                })
        except Exception:
            pass

    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(400)
    page.screenshot(path=str(shot_path), full_page=True)
    try:
        os.chmod(shot_path, 0o600)
    except OSError:
        pass
    submit_name = job.get("submit_button_name", "Submit")
    btn = page.get_by_role("button", name=submit_name, exact=False)
    if btn.count() > 0:
        btn.first.scroll_into_view_if_needed()
    return True, meta


def _wait_passively_on_gate(
    page: Any,
    job: dict[str, Any],
    gate_reason: str,
    shot_path: Path,
    poll_seconds: int,
    timeout_seconds: int,
    stop_event: threading.Event,
) -> tuple[str, str, str]:
    """Keep visible Chrome open passively up to timeout_seconds for user to solve OTP/CAPTCHA."""
    print(
        "GATE_WAIT_FOR_USER:"
        + json.dumps({
            "company": job["company"],
            "role": job["role"],
            "gate": gate_reason,
            "timeout_seconds": timeout_seconds,
            "instruction": "Solve the CAPTCHA/OTP/verification directly in Chrome and finish submitting. Waiting passively without interacting with any gate.",
        }, ensure_ascii=False),
        flush=True,
    )
    deadline = time.monotonic() + timeout_seconds
    while not stop_event.is_set() and time.monotonic() < deadline:
        for _ in range(max(1, poll_seconds)):
            if stop_event.is_set() or page.is_closed():
                break
            try:
                page.wait_for_timeout(1000)
            except Exception:
                break
        if page.is_closed():
            return "blocked", gate_reason, ""
        try:
            body = page.locator("body").inner_text(timeout=5000)
        except Exception:
            continue
        if is_confirmed(body):
            try:
                page.screenshot(path=str(shot_path), full_page=True)
                os.chmod(shot_path, 0o600)
            except Exception:
                pass
            return "submitted", "", body[:400]
    return "timed_out_on_gate", gate_reason, ""


def run_submit_mode(
    context: Any,
    jobs: list[dict[str, Any]],
    resume_path: Path,
    shots_dir: Path,
    keep_unsubmitted: bool,
    preserve_existing: bool = False,
    wait_on_gate: bool = False,
    poll_seconds: int = 5,
    timeout_seconds: int = 900,
    stop_event: threading.Event | None = None,
) -> list[dict[str, Any]]:
    results = []
    ev = stop_event or threading.Event()
    for job in jobs:
        if ev.is_set():
            break
        shot = shots_dir / f"{job['slug']}_filled.png"
        entry = {
            "company": job["company"],
            "role": job["role"],
            "slug": job["slug"],
            "application_url": job["application_url"],
        }
        page = context.new_page()
        try:
            ok_fill, meta = fill_job_page(page, job, resume_path, shot, preserve_existing_global=preserve_existing)
            entry["meta"] = meta
            if not ok_fill:
                entry["status"] = "aborted_prefill"
                if not keep_unsubmitted:
                    shot.unlink(missing_ok=True)
                results.append(entry)
                continue

            gate_before = detect_gate(page)
            if gate_before:
                if wait_on_gate:
                    st, g_rsn, excp = _wait_passively_on_gate(page, job, gate_before, shot, poll_seconds, timeout_seconds, ev)
                    entry["status"] = st
                    if st == "submitted":
                        entry["final_url"] = page.url
                        entry["screenshot"] = str(shot)
                        entry["excerpt"] = excp
                    else:
                        entry["reason"] = g_rsn
                        if not keep_unsubmitted:
                            shot.unlink(missing_ok=True)
                else:
                    entry["status"] = "blocked"
                    entry["reason"] = gate_before
                    if not keep_unsubmitted:
                        shot.unlink(missing_ok=True)
                print(f"RESULT:{json.dumps(entry, ensure_ascii=False)}", flush=True)
                results.append(entry)
                if entry["status"] == "timed_out_on_gate":
                    break
                continue

            submit_name = job.get("submit_button_name", "Submit")
            submit_btn = page.get_by_role("button", name=submit_name, exact=False).first
            try:
                submit_btn.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
            except Exception:
                pass
            submit_btn.click()
            page.wait_for_timeout(8000)
            gate_after = detect_gate(page)
            body = page.locator("body").inner_text(timeout=5000)
            if gate_after:
                if wait_on_gate:
                    st, g_rsn, excp = _wait_passively_on_gate(page, job, gate_after, shot, poll_seconds, timeout_seconds, ev)
                    entry["status"] = st
                    if st == "submitted":
                        entry["final_url"] = page.url
                        entry["screenshot"] = str(shot)
                        entry["excerpt"] = excp
                    else:
                        entry["reason"] = g_rsn
                else:
                    entry["status"] = "blocked"
                    entry["reason"] = gate_after
            elif is_confirmed(body):
                entry["status"] = "submitted"
                entry["final_url"] = page.url
                entry["screenshot"] = str(shot)
            else:
                entry["status"] = "uncertain"
                entry["final_url"] = page.url
                entry["excerpt"] = body[:600]
            if entry["status"] != "submitted" and not keep_unsubmitted:
                shot.unlink(missing_ok=True)
        except Exception as exc:
            entry["status"] = "error"
            entry["error"] = str(exc)
            if not keep_unsubmitted:
                shot.unlink(missing_ok=True)
        finally:
            try:
                if not page.is_closed():
                    page.close()
            except Exception:
                pass
        print(f"RESULT:{json.dumps(entry, ensure_ascii=False)}", flush=True)
        results.append(entry)
        if entry["status"] == "timed_out_on_gate":
            break
    return results


def run_review_mode(
    context: Any,
    jobs: list[dict[str, Any]],
    resume_path: Path,
    shots_dir: Path,
    max_tabs: int,
    poll_seconds: int,
    timeout_seconds: int,
    keep_unsubmitted: bool,
    stop_event: threading.Event,
    preserve_existing: bool = False,
) -> list[dict[str, Any]]:
    results = []
    for start in range(0, len(jobs), max(1, max_tabs)):
        if stop_event.is_set():
            break
        chunk = jobs[start : start + max(1, max_tabs)]
        active: list[tuple[Any, dict[str, Any], Path, dict[str, Any]]] = []
        for job in chunk:
            shot = shots_dir / f"{job['slug']}_filled.png"
            entry = {
                "company": job["company"],
                "role": job["role"],
                "slug": job["slug"],
                "application_url": job["application_url"],
            }
            page = context.new_page()
            try:
                ok_fill, meta = fill_job_page(page, job, resume_path, shot, preserve_existing_global=preserve_existing)
                entry["meta"] = meta
                if ok_fill:
                    entry["screenshot"] = str(shot)
                    active.append((page, job, shot, entry))
                else:
                    entry["status"] = "aborted_prefill"
                    if not keep_unsubmitted:
                        shot.unlink(missing_ok=True)
                    page.close()
                    results.append(entry)
            except Exception as exc:
                entry["status"] = "error"
                entry["error"] = str(exc)
                if not keep_unsubmitted:
                    shot.unlink(missing_ok=True)
                page.close()
                results.append(entry)

        if not active:
            continue

        print(
            "READY_FOR_USER:"
            + json.dumps(
                [
                    {
                        "company": j["company"],
                        "role": j["role"],
                        "screenshot": str(s),
                        "review_flags": j.get("review_flags", []),
                        "comboboxes": e.get("meta", {}).get("comboboxes", {}),
                        "readback_diffs": e.get("meta", {}).get("readback_diffs", []),
                        "consent_warnings": e.get("meta", {}).get("consent_warnings", []),
                    }
                    for _, j, s, e in active
                ],
                ensure_ascii=False,
            ),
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
            next_remaining = []
            for page, job, shot, entry in remaining:
                if page.is_closed():
                    entry["status"] = "closed_unconfirmed"
                    if not keep_unsubmitted:
                        shot.unlink(missing_ok=True)
                        entry.pop("screenshot", None)
                    print(f"RESULT:{json.dumps(entry, ensure_ascii=False)}", flush=True)
                    results.append(entry)
                    continue
                try:
                    body = page.locator("body").inner_text(timeout=5000)
                except Exception:
                    next_remaining.append((page, job, shot, entry))
                    continue
                if is_confirmed(body):
                    entry["status"] = "submitted"
                    entry["final_url"] = page.url
                    entry["excerpt"] = body[:400]
                    print(f"RESULT:{json.dumps(entry, ensure_ascii=False)}", flush=True)
                    results.append(entry)
                    try:
                        page.wait_for_timeout(2000)
                        page.close()
                    except Exception:
                        pass
                else:
                    next_remaining.append((page, job, shot, entry))
            remaining = next_remaining

        for page, _, shot, entry in remaining:
            entry["status"] = "timed_out" if time.monotonic() >= deadline else "stopped"
            if not keep_unsubmitted:
                shot.unlink(missing_ok=True)
                entry.pop("screenshot", None)
            print(f"RESULT:{json.dumps(entry, ensure_ascii=False)}", flush=True)
            results.append(entry)
            try:
                if not page.is_closed():
                    page.close()
            except Exception:
                pass
    return results


def run_portal_auth_mode(
    context: Any,
    auth_url: str,
    company: str,
    ats: str,
    poll_seconds: int,
    timeout_seconds: int,
    stop_event: threading.Event,
) -> dict[str, Any]:
    """Open a job portal login/signup URL in persistent visible Chrome and wait passively.

    Zero-Credential Boundary: NEVER types, reads, inspects, or logs passwords,
    OTPs, passkeys, or cookies. The user creates/signs in manually using Chrome's
    native Password Manager, Passkeys, or Google SSO, and non-secret portal
    metadata is returned for recording in tracker.db (portal_accounts).
    """
    parsed = urllib.parse.urlsplit(auth_url)
    portal_domain = (parsed.hostname or "").lower()
    page = context.new_page()
    page.goto(auth_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1500)

    print(
        "PORTAL_AUTH_HANDOFF:"
        + json.dumps({
            "company": company or portal_domain,
            "portal_domain": portal_domain,
            "ats": ats,
            "url": auth_url,
            "instruction": (
                "Create or sign into your account directly in the visible Chrome window "
                "(save your password in Chrome Password Manager / Passkeys / Google SSO). "
                "The script is waiting passively without reading or touching any credentials."
            ),
        }, ensure_ascii=False),
        flush=True,
    )

    def _has_password_input() -> bool:
        try:
            return bool(page.evaluate(
                "() => [...document.querySelectorAll('input[type=\"password\"]')]"
                ".some(el => el.offsetParent !== null)"
            ))
        except Exception:
            return True

    saw_password_gate = _has_password_input()
    deadline = time.monotonic() + timeout_seconds
    status = "timed_out"
    final_url = page.url

    while not stop_event.is_set() and time.monotonic() < deadline:
        for _ in range(max(1, poll_seconds)):
            if stop_event.is_set() or page.is_closed():
                break
            try:
                page.wait_for_timeout(1000)
            except Exception:
                break
        if page.is_closed():
            status = "closed_by_user"
            break
        final_url = page.url
        has_pw = _has_password_input()
        if saw_password_gate and not has_pw:
            status = "authenticated_or_registered"
            break
        if has_pw:
            saw_password_gate = True

    try:
        if not page.is_closed():
            page.close()
    except Exception:
        pass

    return {
        "status": status,
        "company": company or portal_domain,
        "portal_domain": portal_domain,
        "ats": ats,
        "login_url": auth_url,
        "final_url": final_url,
        "auth_method_suggested": "chrome_password_manager",
        "credential_vault_ref": "Chrome Password Manager",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Pre-fill ATS applications or hand off manual portal login in visible Chrome.")
    parser.add_argument("--plan", help="Path to batch_plan.json generated from drafted job payloads.")
    parser.add_argument("--mode", choices=("review", "submit", "queue", "portal-auth", "normal-chrome"), default="review")
    parser.add_argument("--slugs", nargs="*", help="Optional subset of job slugs from --plan to process.")
    parser.add_argument("--auth-url", help="Portal signup/login URL for --mode portal-auth.")
    parser.add_argument("--company", default="", help="Company name for --mode portal-auth.")
    parser.add_argument("--ats", default="", help="ATS label for --mode portal-auth (e.g., workday, icims).")
    parser.add_argument(
        "--profile-dir",
        default="",
        help="Optional persistent Chrome user-data dir (e.g., ~/.local/share/job-apply-assistant/chrome-profile) so Chrome Password Manager & SSO persist.",
    )
    parser.add_argument(
        "--cdp-url",
        default="",
        help="Attach directly to your already-running normal Google Chrome via CDP ('auto' reads Chrome 144+ chrome://inspect/#remote-debugging DevToolsActivePort, or http://127.0.0.1:9222).",
    )
    parser.add_argument(
        "--wait-for-cdp",
        action="store_true",
        help="With --cdp-url auto, wait passively up to --timeout-seconds for the user to enable chrome://inspect/#remote-debugging.",
    )
    parser.add_argument("--max-tabs", type=int, default=3, help="Max simultaneously open tabs in review mode.")
    parser.add_argument("--poll-seconds", type=int, default=5, help="Passive read-only confirmation poll interval.")
    parser.add_argument("--timeout-seconds", type=int, default=900, help="Max wait seconds per tab batch.")
    parser.add_argument("--keep-unsubmitted", action="store_true", help="Keep filled PNGs even if not submitted.")
    parser.add_argument("--preserve-existing", action="store_true", help="Skip overwriting already non-empty form inputs.")
    parser.add_argument("--wait-on-gate", action="store_true", help="In submit mode, pause passively up to --timeout-seconds on OTP/CAPTCHA gates so the user can complete them in Chrome.")
    parser.add_argument("--validate-only", action="store_true", help="Validate plan limits, files, and consents without launching Chrome.")
    parser.add_argument("--strict-exit", action="store_true", help="Exit with structured status codes (2=validation, 3=blocked gate).")
    parser.add_argument("--out", help="Optional path to write JSON execution summary.")
    args = parser.parse_args()

    if args.mode == "portal-auth":
        if not args.auth_url or not (args.auth_url.startswith("http://") or args.auth_url.startswith("https://")):
            print("ERROR: --mode portal-auth requires a valid http(s) --auth-url", file=sys.stderr)
            sys.exit(EXIT_VALIDATION_FAILED)
        prof_dir = Path(args.profile_dir).expanduser() if args.profile_dir else DEFAULT_CHROME_PROFILE_DIR
        prof_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(prof_dir, 0o700)
        if args.validate_only:
            parsed = urllib.parse.urlsplit(args.auth_url)
            print(json.dumps({
                "status": "ready",
                "mode": "portal-auth",
                "portal_domain": (parsed.hostname or "").lower(),
                "auth_url": args.auth_url,
                "profile_dir": str(prof_dir),
            }, indent=2))
            sys.exit(EXIT_OK)

        from playwright.sync_api import sync_playwright

        stop_event = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
        signal.signal(signal.SIGINT, lambda *_: stop_event.set())

        with sync_playwright() as pw:
            context = pw.chromium.launch_persistent_context(
                user_data_dir=str(prof_dir),
                channel="chrome",
                headless=False,
                slow_mo=60,
                no_viewport=True,
                args=["--ozone-platform-hint=auto", "--start-maximized"],
            )
            res = run_portal_auth_mode(
                context, args.auth_url, args.company, args.ats,
                args.poll_seconds, args.timeout_seconds, stop_event,
            )
            context.close()
        payload = json.dumps(res, indent=2, ensure_ascii=False)
        if args.out:
            out_path = Path(args.out).expanduser()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(payload, encoding="utf-8")
            os.chmod(out_path, 0o600)
        print(payload, flush=True)
        sys.exit(EXIT_OK)

    if not args.plan:
        print("ERROR: --plan is required unless --mode portal-auth is used", file=sys.stderr)
        sys.exit(EXIT_VALIDATION_FAILED)

    plan = json.loads(Path(args.plan).expanduser().read_text(encoding="utf-8"))
    resume_path = Path(plan["resume_path"]).expanduser() if plan.get("resume_path") else None
    shots_dir = Path(plan["screenshots_dir"]).expanduser()

    if args.slugs:
        wanted = set(args.slugs)
        plan["jobs"] = [j for j in plan.get("jobs", []) if j.get("slug") in wanted]

    if args.mode == "normal-chrome":
        validations = [validate_plan_job(j, default_resume=resume_path) for j in plan.get("jobs", [])]
        chrome_bin = next(
            (c for c in ("/opt/google/chrome/chrome", "/usr/bin/google-chrome-stable", "/usr/bin/google-chrome") if os.access(c, os.X_OK)),
            shutil.which("google-chrome") or "",
        )
        if not chrome_bin:
            print("ERROR: Normal Google Chrome binary not found.", file=sys.stderr)
            sys.exit(EXIT_ERROR)
        opened = []
        for job, v in zip(plan.get("jobs", []), validations):
            if len(opened) >= max(1, args.max_tabs):
                break
            if not v["valid"]:
                opened.append({"company": job["company"], "role": job["role"], "slug": job["slug"], "status": "failed_limit_check", "errors": v["errors"]})
                continue
            subprocess.Popen([chrome_bin, job["application_url"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            opened.append({
                "company": job["company"],
                "role": job["role"],
                "slug": job["slug"],
                "application_url": job["application_url"],
                "resume_path": v["resume_path"],
                "cover_letter_path": v["cover_letter_path"],
                "status": "opened_in_normal_chrome",
            })
        payload = json.dumps(opened, indent=2, ensure_ascii=False)
        if args.out:
            out_path = Path(args.out).expanduser()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(payload, encoding="utf-8")
            os.chmod(out_path, 0o600)
        print(payload, flush=True)
        print("BATCH_COMPLETE", flush=True)
        sys.exit(EXIT_OK)

    if args.validate_only:
        validations = [validate_plan_job(j, default_resume=resume_path) for j in plan.get("jobs", [])]
        resume_ok = (resume_path is None) or resume_path.is_file()
        all_ok = resume_ok and all(v["valid"] for v in validations)
        report = {
            "status": "ready" if all_ok else "invalid",
            "resume_path": str(resume_path) if resume_path else "",
            "resume_exists": resume_ok,
            "jobs": validations,
        }
        payload = json.dumps(report, indent=2, ensure_ascii=False)
        if args.out:
            out_path = Path(args.out).expanduser()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(payload, encoding="utf-8")
            os.chmod(out_path, 0o600)
        print(payload)
        sys.exit(EXIT_OK if all_ok else EXIT_VALIDATION_FAILED)

    shots_dir.mkdir(parents=True, exist_ok=True)
    if resume_path is not None and not resume_path.is_file():
        print(f"ERROR: resume file not found: {resume_path}", file=sys.stderr)
        sys.exit(EXIT_ERROR)

    runnable: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    for job in plan.get("jobs", []):
        if job.get("ats_mode") == "manual_regular_browser":
            results.append({
                "company": job["company"],
                "role": job["role"],
                "slug": job["slug"],
                "application_url": job["application_url"],
                "status": "manual_regular_browser",
            })
            continue
        v = validate_plan_job(job, default_resume=resume_path)
        if not v["valid"]:
            results.append({
                "company": job["company"],
                "role": job["role"],
                "slug": job["slug"],
                "application_url": job["application_url"],
                "status": "failed_limit_check",
                "errors": v["errors"],
            })
            continue
        runnable.append(job)

    if runnable:
        from playwright.sync_api import sync_playwright

        stop_event = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
        signal.signal(signal.SIGINT, lambda *_: stop_event.set())

        with sync_playwright() as pw:
            cdp_raw = args.cdp_url or plan.get("cdp_url") or ""
            prof_raw = args.profile_dir or plan.get("chrome_profile_dir") or ""
            browser = None
            connected_via_cdp = False
            if cdp_raw:
                endpoint = (
                    wait_for_cdp_endpoint(cdp_raw, args.timeout_seconds, stop_event)
                    if args.wait_for_cdp
                    else resolve_cdp_endpoint(cdp_raw)
                )
                if not endpoint:
                    print(
                        "ERROR: Normal Chrome remote debugging is not active. Open chrome://inspect/#remote-debugging "
                        "in your normal Chrome window and enable 'Allow remote debugging for this browser instance'.",
                        file=sys.stderr,
                    )
                    sys.exit(EXIT_BLOCKED_GATE)
                print(f"CDP_CONNECTED:{json.dumps({'endpoint': endpoint.split('/devtools/')[0]})}", flush=True)
                browser = pw.chromium.connect_over_cdp(endpoint, is_local=True, slow_mo=60, timeout=60000)
                connected_via_cdp = True
                context = browser.contexts[0] if browser.contexts else browser.new_context()
            elif prof_raw:
                prof_dir = Path(str(prof_raw)).expanduser()
                prof_dir.mkdir(parents=True, exist_ok=True)
                os.chmod(prof_dir, 0o700)
                context = pw.chromium.launch_persistent_context(
                    user_data_dir=str(prof_dir),
                    channel="chrome",
                    headless=False,
                    slow_mo=60,
                    no_viewport=True,
                    args=["--ozone-platform-hint=auto", "--start-maximized"],
                )
            else:
                browser = pw.chromium.launch(
                    channel="chrome",
                    headless=False,
                    slow_mo=60,
                    args=["--ozone-platform-hint=auto", "--start-maximized"],
                )
                browser.on("disconnected", lambda *_: stop_event.set())
                # Use full window dimensions so tall CAPTCHA popups near Submit do not clip.
                context = browser.new_context(no_viewport=True)

            eff_resume = resume_path or Path("")
            if args.mode == "submit":
                results.extend(
                    run_submit_mode(
                        context, runnable, eff_resume, shots_dir, args.keep_unsubmitted,
                        preserve_existing=args.preserve_existing,
                        wait_on_gate=args.wait_on_gate,
                        poll_seconds=args.poll_seconds,
                        timeout_seconds=args.timeout_seconds,
                        stop_event=stop_event,
                    )
                )
            else:
                tabs = 1 if args.mode == "queue" else args.max_tabs
                results.extend(
                    run_review_mode(
                        context,
                        runnable,
                        eff_resume,
                        shots_dir,
                        tabs,
                        args.poll_seconds,
                        args.timeout_seconds,
                        args.keep_unsubmitted,
                        stop_event,
                        preserve_existing=args.preserve_existing,
                    )
                )
            if connected_via_cdp:
                # Disconnect from the user's normal Chrome without closing their browser window.
                try:
                    browser.close()
                except Exception:
                    pass
            elif browser is not None:
                browser.close()
            else:
                context.close()

    payload = json.dumps(results, indent=2, ensure_ascii=False)
    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
        os.chmod(out_path, 0o600)
    print("BATCH_COMPLETE", flush=True)

    if args.strict_exit:
        statuses = {r.get("status") for r in results}
        if "failed_limit_check" in statuses:
            sys.exit(EXIT_VALIDATION_FAILED)
        if "blocked" in statuses or "manual_regular_browser" in statuses:
            sys.exit(EXIT_BLOCKED_GATE)
        if "error" in statuses or "aborted_prefill" in statuses:
            sys.exit(EXIT_ERROR)


if __name__ == "__main__":
    main()
