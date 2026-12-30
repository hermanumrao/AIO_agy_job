---
name: company-outreach-research
description: >-
  Claim-verified company research briefs, ghost-job and employer legitimacy
  checks, multi-JD competency synthesis, zero-login contact discovery URLs,
  and grounded cold-email outreach via RFC-822 .eml drafts and visible-Chrome
  Gmail Compose with tailored PDF attachments (outreach_mailer.py). Use when
  researching a target employer, checking if a job posting is stale or
  suspicious, or preparing and sending human-approved cold emails and referral
  notes without storing Gmail credentials or scraping behind logins.
---

# Company Research & Grounded Cold-Email Outreach

Deliver factual, source-cited employer intelligence and concise, human-approved cold emails using the sender email configured in `~/.local/share/job-apply-assistant/profile.json` (`outreach.sender_email` or `email`)—never storing Gmail passwords/app passwords/OAuth tokens, never scraping behind LinkedIn logins, and never auto-blasting unapproved emails.

- **Cold-Email Outreach CLI:** [outreach_mailer.py](scripts/outreach_mailer.py)

## Progressive References (Load Only When Needed)

- **6-Question Inline-Sourced Company Brief & Multi-JD Synthesis:** [company-intel-protocol.md](references/company-intel-protocol.md)
- **Ghost-Job & Employer Legitimacy Red Flags:** [legitimacy-red-flags.md](references/legitimacy-red-flags.md)
- **Grounded Outreach Templates (<300-char LinkedIn, Cold Email, Referral Blurb):** [outreach-frameworks.md](references/outreach-frameworks.md)

## Workflow

1. **Verify Company Facts Before Claiming Anything (`Source:` vs `Inference:`):**
   - Run 2–3 targeted `search_web` queries for the company's official product/engineering blog, recent funding/news, careers page, and public GitHub org.
   - Label every factual claim with its concrete source URL (`Source: ...`) and mark analytical deductions as `Inference:`. Never fabricate metrics, funding rounds, tech stacks, or employee names.
2. **Discover Related Contacts Safely (Zero Login Scraping):**
   ```bash
   MAILER=~/.gemini/config/plugins/job-apply-assistant/skills/company-outreach-research/scripts/outreach_mailer.py
   python3 "$MAILER" find-contacts-urls --company "<Company>" --role "<Role>" --domain "<company.com>"
   ```
   - Use `search_web` with the suggested public queries to find verified public engineering manager, recruiter, founder, or official careers emails (`email_provenance: "verified_public"` or `"company_careers_inbox"`), and share the LinkedIn people-search URLs for the user to inspect in their own signed-in Chrome window.
   - Never fabricate or blindly guess email addresses; any `unverified_pattern` contact is blocked by default unless explicitly confirmed by the user.
3. **Prepare, Lint, Ground-Check & Build `.eml` + Gmail Compose Drafts:**
   Write a private JSON batch (`messages[]` with `company`, `role`, `recipient_name`, `recipient_title`, `recipient_email`, `email_provenance`, `subject`, `body`, and `attachment_path` pointing to that job's tailored PDF resume from `app_pack.py`) under `~/.local/share/job-apply-assistant/tmp/` (`chmod 0600`) and run:
   ```bash
   python3 "$MAILER" prepare --batch ~/.local/share/job-apply-assistant/tmp/outreach_batch.json --strict
   ```
   This deterministically enforces:
   - **14-day duplicate-contact cooldown** & **daily send cap** (default `5/day`) via `tracker_cli.py`
   - **Recipient provenance check** (`verified_public` / `company_careers_inbox` / `user_supplied`)
   - **Anti-AI-slop voice lint** (`<= 150` words, zero clichés, zero em-dashes, zero placeholders)
   - **Anti-fabrication grounding check** against base resume + `profile.json`
   - **Truthful `"I applied"` check** against `tracker.db`
   - Generates `chmod 0600` RFC-822 `.eml` MIME drafts (with PDF resume attachment) + pre-filled Gmail Web Compose URLs (`authuser=<profile.outreach.sender_email>`).
4. **Present Outreach Review Table & Launch Visible Gmail Compose Only After User Approval:**
   Show the user the exact table (`To`, `Provenance`, `Company/Role`, `Subject`, `Body`, `Attachment`) and ask for approval. Once approved:
   ```bash
   ~/.local/share/job-apply-assistant/.venv/bin/python "$MAILER" open-gmail \
     --plan ~/.local/share/job-apply-assistant/outreach/prepared_outreach.json \
     --confirm-approved --mode review --max-tabs 3
   ```
   - Opens the user's persistent visible Chrome profile (`~/.local/share/job-apply-assistant/chrome-profile`, `chmod 700`).
   - If Gmail isn't signed in yet, waits passively while the user signs into their Gmail account directly in Chrome (zero passwords/OTPs/tokens touched!).
   - Pre-fills each Gmail Compose tab (`To`, `Subject`, `Body`), attaches the job's tailored PDF resume, waits passively while the user clicks **Send**, and updates `tracker.db` `outreach_log` to `sent_confirmed` once `"Message sent"` appears.
   - Zero-Playwright alternative: pass `--mode open-urls --confirm-approved` to open the pre-filled Gmail Compose tabs directly in regular `google-chrome`.
