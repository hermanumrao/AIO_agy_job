# Follow-Up Cadence & Stale Pending Verification Reaper

Run `tracker_cli.py followup --days 7 --pending-days 2` at the start of recurring job-search sessions (zero network cost).

## Recommended Cadence

| Stage | Days Quiet | Recommended Action |
|---|---:|---|
| `pending_verification` | `>= 2 days` | Re-verify posting liveness (`inspect_posting.py`) before spending time; walk through via `open_prefill.py --mode queue` or mark `skipped` if closed. |
| `applied` (no reply) | `7–10 business days` | Draft one brief, polite follow-up note if you have a real contact (never auto-send; keep under 90 words). |
| `screen` / `interview` (no update) | `5–7 business days` | Draft a concise thank-you / timeline check referencing one specific detail from the interview. |
| `applied` (still quiet) | `>= 21–30 days` | Consider transitioning to `ghosted` to keep active pipeline metrics clean. |

## Duplicate & Cooldown Discipline

- Before applying to any new posting, run `tracker_cli.py has-applied --url ... --company ... --role ...`.
- Avoid submitting more than `max_company_apps_per_30d` (default `2`) applications to the same company within 30 days unless a recruiter specifically invites you to apply to multiple reqs.
- Enforce a **14-day duplicate-outreach guard** before messaging the same recruiter or hiring manager twice.
