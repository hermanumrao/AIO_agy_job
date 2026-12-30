# Job Apply Assistant (`v2.2.0`) — Antigravity Plugin Package

A complete, safe, deterministic-first **Google Antigravity** plugin covering the entire job search lifecycle — from zero-tab multi-ATS discovery and prompt-injection-guarded JD inspection to per-job tailored Overleaf resumes/cover letters/work-sample briefs, Zero-Credential portal login handoff, single-browser Playwright form pre-fill & submission, grounded cold-email outreach, event-sourced pipeline analytics, and interview/offer coaching.

**Author:** Herman Singh Umrao (`umraoherman@gmail.com`) · **License:** MIT · **Schema:** Antigravity Plugin v1 (`https://antigravity.google/schemas/v1/plugin.json`)

---

## Effortless 1-Prompt Installation (Zero Manual Intervention)

You do **not** need to run manual commands or edit config files.

1. Download/open this `AI)_agy_job` folder in **Google Antigravity** (App or CLI).
2. Send this single prompt to Antigravity:

```text
Read install.md and set up the plugin.
```

That's it. Antigravity reads [`install.md`](install.md) and automatically handles the entire setup seamlessly without requiring you to intervene:
- Locates and validates the plugin bundle (`agy plugin validate --strict`).
- Installs the plugin (6 skills, 3 subagents, 1 governance rule) into your Antigravity environment.
- Initializes the private, isolated runtime (`~/.local/share/job-apply-assistant/` with `0700`/`0600` permissions, reusable Python `.venv` with `playwright` + `pypdf`, SQLite tracker, and persistent Chrome profile directory).
- Checks Google Chrome and the Overleaf/LaTeX/PDF QA toolchain (`pdflatex`, `pdftoppm`, `pdfinfo`, `pdftotext`, `gs`) across Linux and macOS.
- Runs the full preflight health check (`doctor.py`) and the complete **19-test verification suite**, then prints a clean readiness report.

*(Prefer manual CLI installation or need OS-specific dependency notes? Everything is documented step-by-step inside [`install.md`](install.md).)*

---

## What's Inside `share/`

| Path | Purpose |
|---|---|
| `README.md` | Quick 1-prompt setup guide and complete capability overview (this file). |
| `install.md` | Self-contained, agent-executable setup, verification, troubleshooting, and upgrade/uninstall runbook. |
| `job-apply-assistant/` *(or `job-apply-assistant-v2.2.0.zip`)* | Complete, strictly validated Antigravity v1 plugin package (`v2.2.0`) — 100% PII-free and portable across Linux and macOS. |

---

## Everything This Plugin Can Do

### 1. Zero-Tab Multi-ATS Job Discovery (`13` ATS APIs + `5` Zero-Key Feeds)
- Queries **13 public, unauthenticated ATS APIs** directly over HTTP/JSON without opening browser tabs:
  - **Greenhouse** (US & EU), **Ashby**, **Lever** (US & EU), **SmartRecruiters**, **Recruitee**, **Workday**, **Personio**, **Teamtailor**, **BambooHR**, **Breezy HR**, **Pinpoint**, **Rippling**, and **Workable** *(discovery-only)*.
- Scans **5 zero-key job feeds**: **Hacker News Who's Hiring**, **RemoteOK**, **Remotive**, **Arbeitnow**, and **Himalayas**.
- Auto-resolves company slugs and careers URLs (`--resolve`), tracks net-new postings across runs (`seen_jobs.json`, `--only-new`), collapses multi-city reposts (`--consolidate-reposts`), filters stale/ghost listings (`--max-age-days`), excludes unwanted title seniority or companies, supports custom location ratios (e.g., `1:1:1` local : national : international), and guards against duplicates and rolling 30-day per-company caps.

### 2. Prompt-Injection-Guarded JD Inspection & 3-Way Fit Triage (`jd-viewer` Subagent)
- Inspects candidate job URLs concurrently via HTTP/API (`inspect_posting.py`) with zero browser tabs.
- **`posting_guard` untrusted-content isolation:** strips hidden CSS/zero-width prompt-injection traps, flags instruction-shaped text (`integrity_status: WARN`), and quotes employer AI-prohibition policies (`ai_prohibited_policy`) and hard sponsorship/citizenship/clearance gates (`hard_gate_quotes`).
- Extracts full ATS form field schemas (required/optional fields, dropdown options, word/character limits, consent notices, and login/CAPTCHA indicators).
- Runs deterministic **3-Way Fit Scoring (`score-fit`)** separating holistic fit, ATS keyword evidence, and hard knockouts into `A_APPLY_NOW`, `B_TAILOR_FIRST`, and `C_SKIP_OR_VERIFY`.

### 3. Per-Job Customized Overleaf Document Packs (`document-creator-editor` Subagent)
- Auto-detects required and high-value attachments per job (`app_pack.py`) and builds a dedicated, private pack under `~/.local/share/job-apply-assistant/applications/YYYY-MM-DD_<company>_<role>/`.
- Compiles Overleaf-compatible `.tex`, uploadable `_overleaf.zip`, `.pdf`, and plain `.txt` outputs across **6 templates**:
  1. **ATS-Classic Single-Column Resume** (`resume_ats_classic`)
  2. **Modern Clean Resume** (`resume_overleaf`)
  3. **Tailored Cover Letter** (`cover_letter_overleaf` — PDF + pasteable `.txt`)
  4. **Verified Engineering Work-Samples / Portfolio Brief** (`project_brief_overleaf`)
  5. **References Sheet** (`references_overleaf` — generated only from user-confirmed references)
  6. **Technical Statement / Report** (`article_report_overleaf`)
- Enforces bounded `--fit-pages` page fitting (crisp 1-page resumes with zero overflow), `check-ats --strict` PDF audit (extractable text layer, clickable URIs, zero Type 3 fonts, zero ligature issues), and mandatory **150 DPI PNG visual QA**.
- Includes full PDF utilities (`overleaf_pdf.py`): merge, split, rotate, watermark, compress, and DOCX/ODT/HTML/TXT-to-PDF conversion.

### 4. Anti-Fabrication Grounding, Anti-AI-Slop Linting & Independent Audits (`career-auditor-coach` Subagent)
- **Strict Claim Grounding (`verify-grounding --strict`):** cross-checks every drafted resume, cover letter, work-sample brief, form answer, and cold email against your verified base resume, `profile.json`, and `career_corpus.json` — blocking fabricated skills, employers, dates, metrics, unresolved `[TBD]` placeholders, and confidential employer details (`keep_current_work_confidential`).
- **Human-Voice Anti-Slop & JD Echo-Trap Lint (`lint-voice --strict`):** eliminates AI clichés, em-dashes, passive openers, and verbatim JD lifts while checking word caps on **both** whitespace and hyphen-split counts.
- **ATS v3 Scoring (`audit-ats`):** evaluates parseability, structure, and bullet-evidenced keywords (penalizing Skills-only `listOnly` terms).
- **Independent Fresh-Eyes Review (`career-auditor-coach`):** read-only subagent runs 6-second recruiter scans and hiring-manager claim interrogation before high-stakes submissions.

### 5. Single-Browser Playwright Form Pre-Fill, Auto-Submit & Zero-Credential Portal Login Handoff
- **Pre-Flight Plan Validation (`open_prefill.py --validate-only`):** verifies word/char limits, placeholder-free values, per-job tailored PDF paths, and split-consent warnings before launching Chrome.
- **Smart Form Automation:** uploads each job's tailored resume, cover letter, and extra documents; fills text inputs, textareas, Ashby/Greenhouse/Lever location comboboxes, custom buttons/dropdowns, and structured education Month/Year date widgets; skips hidden anti-bot honeypots; runs post-fill DOM read-back verification (`readback_diffs`) to catch ATS auto-parse overwrites; captures `chmod 0600` confirmation screenshots and automatically cleans up unsubmitted ones.
- **Flexible Submission Modes:**
  - `--mode review` *(default)*: pre-fills tabs cleanly for human review before clicking Submit.
  - `--mode submit --wait-on-gate`: automatically submits clean forms and waits passively (e.g., up to 15 minutes) whenever a CAPTCHA or email verification code appears so you can complete it manually — **zero stealth flags, zero CAPTCHA/OTP bypasses**.
  - `--mode queue`: resumes `pending_verification` items one-by-one.
- **Assisted Portal Account Creation (`--mode portal-auth`):** opens Workday, iCIMS, Taleo, or custom login portals in your persistent visible Chrome window (`~/.local/share/job-apply-assistant/chrome-profile`, `chmod 700`) so you create or sign in directly via Chrome Password Manager, Passkeys, or Google SSO while storing **only non-secret metadata** in SQLite.

### 6. Event-Sourced SQLite + Auto-Synced Markdown Pipeline Tracker (`tracker_cli.py`)
- Maintains a private (`chmod 0600`) SQLite ledger (`tracker.db`) automatically synced to human-readable `tracker.md`.
- Tracks every stage transition chronologically (`applied`, `pending_verification`, `screen`, `interview`, `offer`, `rejected`, `withdrawn`, `ghosted`, `skipped`), computes funnel conversion & source response-rate analytics (`stats`), surfaces overdue follow-ups and stale pending verifications (`followup`), manages persistent company watchlists (`watchlist`), guards against duplicates and rolling 30-day per-company caps (`has-applied`), stores non-secret `portal_accounts` (programmatically rejecting raw secrets/passwords/tokens), logs outreach cooldowns (`outreach`), and exports private CSV backups (`export-csv`).

### 7. Claim-Verified Company Research & Grounded Cold-Email Outreach (`outreach_mailer.py`)
- Builds inline-sourced 6-question company intelligence briefs, checks for ghost-job / employer scam red flags, and generates zero-login LinkedIn and web contact search URLs (`find-contacts-urls`).
- Prepares grounded, concise cold emails (`prepare`) enforcing verified recipient email provenance (blocking guessed emails unless explicitly user-confirmed), 14-day duplicate-contact cooldown, daily send cap (default `5/day`), voice lint, grounding verification, and truthful application-status checks.
- Writes RFC-822 `.eml` drafts (`chmod 0600`) with tailored PDF resume attachments and opens pre-filled **Gmail Compose** tabs in visible Chrome (`open-gmail --confirm-approved`) only after explicit human approval so you review and click Send — zero Gmail passwords or OAuth tokens stored.

### 8. Interview Preparation & Offer Negotiation Coach (`interview-offer-coach`)
- Builds a reusable, evidence-backed **STAR+R storybank** (`storybank/`).
- Generates role-specific claim-interrogation prep briefs and 1-page Day-Of cheat sheets.
- Runs anti-flattery **5-dimension mock interviews** with structured post-interview debriefs.
- Normalizes multi-component **Total Compensation (TC)** offers and runs realistic salary negotiation simulations.

### 9. Strict Privacy, Security & Zero-Credential Guarantees
- **100% PII-Free Plugin Directory:** all personal data (`profile.json`, resumes, `tracker.db`, `applications/`, `outreach/`, `chrome-profile/`, `storybank/`, `screenshots/`) stays isolated in `~/.local/share/job-apply-assistant/` with `0700`/`0600` permissions — plugin updates never overwrite your data.
- **Absolute Zero-Credential Boundary:** never asks for, accepts, logs, types, reads, or stores passwords, app passwords, passkeys, PINs, OTPs, 2FA/MFA codes, cookies, or OAuth tokens.
- **Split-Consent Human Guardrail:** never auto-checks binding arbitration, marketing/SMS/WhatsApp, background checks, or AI video/biometric recording checkboxes.
- **Zero Anti-Bot Bypasses:** never solves, clicks through, or bypasses CAPTCHAs, OTPs, or login walls, and adds zero browser stealth flags.

---

## Architecture at a Glance

- **6 Progressive-Disclosure Skills:** `job-apply`, `resume-ats-tailor`, `overleaf-pdf-editor`, `job-tracker-pipeline`, `company-outreach-research`, `interview-offer-coach`
- **3 Scoped Subagents:** `jd-viewer` *(read-only)*, `document-creator-editor`, `career-auditor-coach` *(read-only)*
- **1 Governance Rule:** `rules/AGENTS.md` (Zero-Credential, anti-fabrication, prompt-injection isolation, and pipeline invariants)
- **Automated Test Suite:** 19 deterministic unit & integration tests (`tests/test_job_apply_plugin.py`)

---

## Starter Prompts Once Installed

After setup completes, just ask Antigravity naturally:
- *"Set up my job profile from my resume at `~/resume.pdf` and scan 13 public ATS boards for my target roles."*
- *"Build a tailored 1-page resume, cover letter, and work-samples brief for `<job-url>`, audit it with fresh eyes, and pre-fill the application."*
- *"Check my application funnel stats and surface any overdue follow-ups or pending verifications."*
- *"Research `<Company>`, find hiring-manager contact search links, and prepare a grounded cold-email draft with my tailored resume."*
- *"Run an anti-flattery mock interview for `<Company> <Role>` and help me compare my offer's total compensation."*
