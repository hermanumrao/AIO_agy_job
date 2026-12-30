---
name: job-tracker-pipeline
description: >-
  Event-sourced SQLite and auto-synced Markdown job application tracker with
  duplicate/30-day company-cap guards, conversion funnel analytics, source
  response rates, overdue follow-up sweeps, company ATS watchlist management,
  and recruiter reply triage. Use when logging applications, updating interview
  or offer stages, reviewing funnel metrics, checking overdue follow-ups, or
  importing/exporting application history.
---

# Job Application Pipeline Tracker & Analytics

Maintain an accurate, private (`chmod 0600`) application ledger in `~/.local/share/job-apply-assistant/tracker.db` that automatically keeps `~/.local/share/job-apply-assistant/tracker.md` synchronized.

- **Tracker CLI:** [tracker_cli.py](scripts/tracker_cli.py)

## Progressive References (Load Only When Needed)

- **Lifecycle States, Event Ordering & Source Attribution:** [lifecycle-states.md](references/lifecycle-states.md)
- **Follow-Up Cadence & Stale Pending Reaper:** [followup-cadence.md](references/followup-cadence.md)
- **Recruiter Reply Triage & Rejection Postmortem:** [inbox-triage.md](references/inbox-triage.md)

## Common CLI Operations

```bash
CLI=~/.gemini/config/plugins/job-apply-assistant/skills/job-tracker-pipeline/scripts/tracker_cli.py

# Initialize (or migrate an existing v1.1 tracker.md losslessly)
python3 "$CLI" init
python3 "$CLI" import-md

# Pre-flight duplicate & rolling 30-day company cap check
python3 "$CLI" has-applied --url "<url>" --company "Acme" --role "Backend Engineer"

# Log a submitted, pending_verification, or skipped application
python3 "$CLI" add \
  --company "Acme" --role "Backend Engineer" --status applied \
  --ats greenhouse --source ats_direct --fit-score 84 \
  --url "https://boards.greenhouse.io/acme/jobs/123" \
  --resume-version "RiveraAlex_Backend_Acme_202612.pdf" \
  --screenshot "~/.local/share/job-apply-assistant/screenshots/acme_filled.png"

# Advance stage (enforces chronological dates & terminal-state guard)
python3 "$CLI" move --id 1 --status screen --note "Recruiter intro scheduled"

# Funnel conversion, response rate by source, and avg days per stage
python3 "$CLI" stats

# Surface overdue applications (>=7d) and stale pending verifications (>=2d)
python3 "$CLI" followup --days 7 --pending-days 2

# Manage persistent company watchlist and export for ats_boards.py --watchlist
python3 "$CLI" watchlist add --target greenhouse:stripe --company Stripe
python3 "$CLI" watchlist export

# Zero-Credential Portal Accounts Registry (non-secret metadata only; rejects passwords/tokens)
python3 "$CLI" portal-account add \
  --domain "acme.wd5.myworkdayjobs.com" --company "Acme" --ats workday \
  --login-url "https://acme.wd5.myworkdayjobs.com/External/login" \
  --auth-method chrome_password_manager --vault-ref "Chrome Password Manager"
python3 "$CLI" portal-account get --domain "acme.wd5.myworkdayjobs.com"
python3 "$CLI" portal-account list

# Outreach Cooldown & Ledger (14-day duplicate cooldown + daily send cap)
python3 "$CLI" outreach can-contact --recipient-email "hiring@acme.example" --cooldown-days 14 --daily-cap 5
python3 "$CLI" outreach list --company "Acme"

# Export private CSV backup (chmod 0600)
python3 "$CLI" export-csv --out ~/.local/share/job-apply-assistant/applications_export.csv
```

## Hygiene Rules

1. **Confirm before marking `applied`:** Only transition a role to `applied` after observing real confirmation-page evidence (or explicit user confirmation). Keep gated roles in `pending_verification` until completed.
2. **Never silently overwrite user notes:** Separate system/gate notes (`--system-notes`) from user notes (`--notes`).
3. **Never delete historical rows automatically:** Use `withdrawn`, `rejected`, `skipped`, or `ghosted` terminal states so conversion analytics stay accurate.
4. **Keep PII out of the plugin directory:** Always keep `tracker.db`, `tracker.md`, and CSV exports under `~/.local/share/job-apply-assistant/` with `0600` permissions.
