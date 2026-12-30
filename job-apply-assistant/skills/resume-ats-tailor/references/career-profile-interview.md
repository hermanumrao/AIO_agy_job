# Master Career Corpus Interview & Confidentiality Gate

Load this reference when onboarding a candidate's master career history, enriching `profile.json`, or resolving missing facts during tailoring.

## 1. Harvest Before Asking (Frontier-Round Intake)

1. **Read existing artifacts first:** Extract facts from the user's base resume (PDF/DOCX, or LinkedIn "Save to PDF" export), portfolio/GitHub links, and any existing `profile.json`—never re-ask details already clearly stated.
2. **Scan embedded URLs:** Preserve exact `github.com/...`, `linkedin.com/in/...`, and portfolio URLs extracted from PDF text/annotations.
3. **Ask 3–5 focused questions per round** with recommended defaults, focusing only on genuinely missing decisions or unquantified accomplishments.
4. **Tag provenance explicitly:** Mark any tentative or approximate metric as `[TO_CONFIRM]` in working notes until confirmed by the user. Never allow `[TO_CONFIRM]` claims into final PDFs or ATS forms.

## 2. Role-Track & Seniority Calibration

- **New Grad / 0–2 YOE:** 1 page strictly; section order `education -> skills -> experience -> projects` (or `experience -> projects -> skills -> education` once full-time work exceeds 1 year).
- **Mid / Senior IC (3–7 YOE):** 1–2 pages (1 page preferred for US startups); lead with `summary -> experience -> projects -> skills -> education`.
- **Staff / Principal / EM (8+ YOE):** Up to 2 pages; emphasize scope, cross-team architecture, reliability, and business impact; keep older (>10 yr) roles condensed.
- **Regional Paper Defaults:** `letterpaper` for US/Canada; `a4paper` for India, EU, UK, Australia, and Singapore.

## 3. Confidentiality & Disclosure-Approval Gate

When `keep_current_work_confidential` is `true`:
- Record any internal team names, codenames, unreleased product names, internal customer names, or proprietary metrics in `profile.json`'s `confidential_blocklist` (`do_not_use_terms`).
- Run `resume_ats_audit.py verify-grounding --blocklist ... --strict` on every tailored resume, cover letter, and open-ended ATS response.
- If a form asks about current-employer projects, describe work strictly at the base resume's public abstraction level and state cleanly that internal team structure and proprietary project details are confidential.
