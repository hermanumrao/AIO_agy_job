# Inline-Sourced Company Intelligence Protocol

Build concise, claim-verified company briefs that ground *"Why this company?"* ATS answers, cover letters, outreach hooks, and interview questions.

## 6-Question Company Brief Checklist

For every high-priority target company, answer these 6 questions using public sources (`search_web` on company website, engineering blog, public GitHub, SEC/funding announcements, and ATS board):

1. **Product & Customer:** What exact product do they sell, to whom, and how do they make money? (`Source: <url>`)
2. **Stage, Size & Momentum:** Public vs. startup stage, latest verified funding/revenue/growth milestone, or recent restructuring/layoffs. (`Source: <url>`)
3. **Engineering Stack & Technical Problems:** Languages, cloud/infra, scale challenges observed across their engineering blog, GitHub repos, or live ATS postings (`ats_boards.py`). (`Source: <url>`)
4. **Role & Team Context:** Why does this specific team/role appear open right now? (New product line, platform scaling, backfill?) (`Inference:` clearly marked if not explicitly stated.)
5. **Work Mode, Locations & Visa History:** Verified office hubs, remote/hybrid stance, and public sponsorship stance if stated in JDs (`hard_gate_quotes`).
6. **Smart Questions to Ask the Interviewer:** 2–3 specific, non-generic questions grounded in findings 1–4.

## Multi-JD Competency Synthesis

When a target company has 3+ open roles on `ats_boards.py`, inspect overlapping titles and snippets across its board to surface:
- Core shared tech stack across teams
- Whether hiring is concentrated in one hub/city
- Seniority distribution (junior vs. senior-heavy team)

## Strict Anti-Fabrication Rule

If a fact cannot be verified from a public source or the JD, write **`Not publicly disclosed`**—never guess funding figures, headcount, culture traits, or manager names.
