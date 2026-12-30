# Grounded Outreach Frameworks (Clipboard-First, Zero Auto-Send)

Run `resume_ats_audit.py lint-voice --doc-type outreach --strict` on every draft. Never fabricate familiarity, never claim `"I applied"` unless `tracker_cli.py` confirms status `applied`, and never auto-send messages.

## 1. LinkedIn Connection Request (`<= 300` Characters Hard Limit)

Formula: **Specific Hook + 1 Quantified Proof Point + Low-Pressure Ask**

- Verify exact character count (`--max-chars 300`).
- Zero AI clichés (*"I hope this finds you well"*, *"passionate"*, *"synergy"*), zero em-dashes.
- Example structure:
  > Hi [Name], saw your team's [Role] opening on [Company]'s careers page. I build [stack/domain] systems (most recently [one verified outcome]). Would love to connect and learn how the team approaches [specific technical topic].

## 2. Hiring Manager / Recruiter Cold Email (`<= 110` Words)

Formula: **Subject (`Role — Specific Proof`) + 1-Line Context + 2-Sentence Verified Match + 1-Line Conditional CTA**

- Subject: `[Role Title] — [Candidate Name] ([1 concrete relevant credential/stack])`
- Line 1 (Hook): Mention the exact role and one real public fact about their product/team.
- Line 2–3 (Proof): Share 1–2 verified, quantified achievements directly matching the JD's top technical need.
- Line 4 (Conditional Ask): Low-friction question (*"If you're still reviewing candidates for this req, would it make sense to share a 1-page summary of my [relevant] work?"*).
- Do **not** attach unsolicited large files unless requested; link clean portfolio/GitHub URLs.

## 3. Ready-to-Forward Referral Blurb (For Warm Contacts)

Make referring you effortless by giving your contact two short pieces:
1. **Personal 2-line note to your contact** asking whether they feel comfortable referring you (never pressuring).
2. **Copy-pasteable 3-sentence third-person blurb** (Role title + exact ATS job URL + 2 verified technical proof points + link to tailored PDF filename) they can drop directly into their internal referral portal.

## 4. Safe Contact Discovery (No Login Scraping)

Give the user clickable search links to run in their own signed-in browser:
- `https://www.linkedin.com/search/results/people/?keywords=<Company>+<Team>+Engineering+Manager`
- `https://www.linkedin.com/search/results/people/?keywords=<Company>+Technical+Recruiter`
