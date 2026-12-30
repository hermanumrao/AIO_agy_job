# Job Apply Assistant (`v2.2.0`)

A safe, deterministic-first, end-to-end Antigravity plugin covering the complete job search lifecycle — from zero-tab multi-ATS discovery, prompt-injection-guarded JD inspection, and **Zero-Credential portal login handoff & SQLite account tracking** to **per-job customized Overleaf resume/cover-letter/work-sample/references document packs**, **human-approved cold-email outreach via visible Chrome Gmail Compose**, event-sourced funnel analytics, interview/offer coaching, and single-browser Playwright form pre-fill.

**Author:** Herman Singh Umrao (`umraoherman@gmail.com`) · **License:** MIT

## Quick Install (Antigravity CLI & App)

```bash
# 1. Validate the packaged .zip archive (or unzipped plugin folder) directly
agy plugin validate --strict ./job-apply-assistant-v2.2.0.zip

# 2. Unzip and install into your Antigravity environment
unzip job-apply-assistant-v2.2.0.zip
agy plugin install ./job-apply-assistant

# 3. Verify all 6 skills, 3 subagents, and rules loaded cleanly
agy plugin list --json
```

You can also place the unzipped `job-apply-assistant/` directory directly under `~/.gemini/config/plugins/job-apply-assistant/` (global across all workspaces) or `<workspace>/.agents/plugins/job-apply-assistant/` (single workspace).

## Architecture Overview

### 6 Modular Progressive-Disclosure Skills

| Skill | Purpose | Deterministic Scripts |
|---|---|---|
| `job-apply` | End-to-end discovery across 13 public ATS APIs + 5 zero-key feeds, guarded HTTP inspection, 3-way fit triage, persistent Chrome portal-login handoff (`--mode portal-auth`), per-job attachment pre-fill, and pending verification queue. | `doctor.py`, `setup.sh`, `ats_boards.py`, `inspect_posting.py`, `open_prefill.py` |
| `resume-ats-tailor` | Master career corpus onboarding, **per-job customized application pack builder (`app_pack.py`)** auto-detecting required documents, ATS v3 `listOnly` scoring, anti-AI-slop & JD Echo-Trap linting, and claim-grounding whitelist verification. | `resume_ats_audit.py`, `app_pack.py` |
| `overleaf-pdf-editor` | Overleaf-compatible LaTeX templates (`resume_ats_classic`, `resume_overleaf`, `cover_letter_overleaf`, `project_brief_overleaf`, `references_overleaf`, `article_report_overleaf`), bounded `--fit-pages`, `check-ats` PDF verification, PDF editing, and PNG visual QA. | `overleaf_pdf.py` |
| `job-tracker-pipeline` | Event-sourced SQLite (`tracker.db`, `chmod 0600`) with automatic `tracker.md` sync: applications & funnel analytics, **Zero-Credential `portal_accounts` registry**, **`outreach_log` with 14-day cooldown & daily send cap**, overdue follow-ups, rolling 30-day company caps, and watchlists. | `tracker_cli.py` |
| `company-outreach-research` | Inline-sourced 6-question company intel briefs, ghost-job & scam red-flag checks, zero-login contact search URLs, and **grounded cold-email outreach (`outreach_mailer.py`)** generating RFC-822 `.eml` drafts with PDF attachments + pre-filled Gmail Compose review tabs in visible Chrome. | `outreach_mailer.py` |
| `interview-offer-coach` | Persistent STAR+R storybank, claim-interrogation prep briefs, Day-Of 1-page cheat sheets, 5-dimension anti-flattery mock interviews + debriefs, and offer TC normalization & negotiation simulation. | *(uses `resume_ats_audit.py`, `tracker_cli.py`)* |

### 3 Scoped Subagents

- **`jd-viewer`** *(read-only)*: Concurrent 13-ATS + 5-feed discovery, `posting_guard` HTTP/API inspection, and deterministic 3-way fit triage with zero browser tabs.
- **`document-creator-editor`**: Per-job customized Overleaf/LaTeX/PDF pack builder (`app_pack.py` + `overleaf_pdf.py`) enforcing `lint-voice`, `verify-grounding`, `check-ats`, `chmod 0600`, and visual PNG QA.
- **`career-auditor-coach`** *(read-only)*: Isolated fresh-eyes resume/cover-letter/pack critic, anti-flattery mock interviewer, and offer negotiation analyst.

## Core Safety & Zero-Credential Invariants

1. **Zero PII in Plugin Files**: All personal state (`profile.json`, `tracker.db`, `tracker.md`, `seen_jobs.json`, `applications/`, `outreach/`, `chrome-profile/`, `storybank/`, `screenshots/`) lives strictly in `~/.local/share/job-apply-assistant/` with `0700`/`0600` permissions.
2. **Zero-Credential Boundary for Portal Logins & Gmail**: Never stores raw passwords, app passwords, OTPs, cookies, or OAuth tokens in SQLite or files (`tracker_cli.py` programmatically rejects secret patterns). Portal signups/logins and Gmail sessions run in the user's persistent visible Chrome profile (`~/.local/share/job-apply-assistant/chrome-profile`, `chmod 700`) using Chrome Password Manager / Passkeys / Google SSO while `tracker.db` stores only non-secret portal metadata (`portal_domain`, `company`, `ats`, `auth_method`, `credential_vault_ref`).
3. **Human-Approved Cold Email Sending**: `outreach_mailer.py` enforces verified email provenance, 14-day duplicate-contact cooldown, daily send cap (default `5/day`), anti-slop voice lint, claim grounding, and explicit user review before opening pre-filled Gmail Compose tabs with tailored PDF attachments so the user clicks Send.
4. **Untrusted-Content Prompt-Injection Isolation**: `inspect_posting.py` strips hidden CSS/zero-width traps and isolates instruction-shaped directives (`integrity_status: WARN`).
5. **Zero Fabrication & Zero Verification Bypasses**: `verify-grounding` blocks unbacked metrics/skills/placeholders/confidential leaks; `open_prefill.py` skips honeypots, flags sensitive consents, adds zero stealth flags, and never bypasses CAPTCHAs/OTPs.

## Quick Verification

```bash
agy plugin validate --strict ~/.gemini/config/plugins/job-apply-assistant
python3 ~/.gemini/config/plugins/job-apply-assistant/skills/job-apply/scripts/doctor.py
python3 -m unittest discover -s ~/.gemini/config/plugins/job-apply-assistant/tests -v
```
