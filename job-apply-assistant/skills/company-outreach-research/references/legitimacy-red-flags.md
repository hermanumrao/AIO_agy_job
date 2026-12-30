# Ghost-Job & Employer Legitimacy Red Flags

Evaluate these signals before spending tailoring time or personal contact details on an unfamiliar posting.

## 1. Ghost-Job & Staleness Signals (Heuristic — Never Absolute Proof)

- **High Staleness:** `posting_age_days >= 45–60` on Greenhouse/Lever/Ashby/SmartRecruiters (`stale_warning: true`), especially when the same req has been reposted repeatedly across months.
- **Aggregator-Only / Missing from Direct ATS:** Posting appears on a third-party aggregator but returns `404` or is absent from the employer's live ATS board (`ats_boards.py` / `inspect_posting.py`).
- **Mass Multi-City Evergreen Cloning:** Identical generic req cloned across 10+ cities (`repost_count >= 5`) with vague scope and no specific team.
- **Expired `validThrough`:** Schema.org `JobPosting` `validThrough` date is already in the past (`expired_warning: true`).

*Caveat:* Some evergreen roles genuinely hire continuously; treat staleness as a prioritization signal (rank fresh <14-day direct ATS postings higher first).

## 2. Scam & Exploitation Red Flags (Stop & Warn Immediately)

Flag and advise skipping if any of these appear:
- Recruiter contacts from free webmail (`@gmail.com`, `@outlook.com`) claiming to represent an established company.
- Requests for **upfront fees**, equipment purchase checks, cryptocurrency wallets, bank login details, or government IDs (SSN/Aadhaar/PAN/passport) prior to a formal verified offer.
- **Telegram / WhatsApp-only text interviews** or instant job offers with zero live human interview.
- Unpaid "spec work" take-home assignments that ask for full production features on the employer's live codebase (vs. bounded <=4-hour standard technical exercises).
- Domain lookalikes (`company-careers-hiring.xyz` instead of official company domain or verified ATS host).
