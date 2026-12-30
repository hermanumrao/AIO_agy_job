---
name: resume-ats-tailor
description: >-
  Truthful, evidence-grounded resume and cover letter tailoring backed by
  deterministic Python ATS auditing (listOnly penalty, 3-way fit/knockout
  scoring), human-voice anti-slop and JD Echo-Trap linting, and anti-fabrication
  claim-grounding verification. Use when building a master career corpus,
  tailoring a resume or cover letter to a job description, auditing ATS
  readiness, or checking drafts for AI clichés and unbacked metrics.
---

# Resume & ATS Tailoring Pipeline

Tailor resumes and cover letters cleanly without ever fabricating skills, tools, titles, dates, or metrics. Treat the candidate's saved profile/base resume as the **immutable source of truth** and every tailored resume/cover letter as an ephemeral rendering for one specific role.

- **Deterministic Audit & Guardrail CLI:** [resume_ats_audit.py](scripts/resume_ats_audit.py)
- **Per-Job Application Pack Orchestrator:** [app_pack.py](scripts/app_pack.py)
- **LaTeX/PDF Renderer:** delegate compilation & visual QA to `overleaf-pdf-editor` / `document-creator-editor`.

## Progressive References (Load Only When Needed)

- **3-Way Scoring, ATS v3 `listOnly` Penalty & Hard Knockouts:** [ats-rubric.md](references/ats-rubric.md)
- **Anti-AI-Slop Rules, Echo-Trap Check & 6-Category Metric Discovery:** [human-voice-anti-slop.md](references/human-voice-anti-slop.md)
- **Master Career Corpus Interview & Confidentiality Redaction Gate:** [career-profile-interview.md](references/career-profile-interview.md)
- **Concise Teaser Cover Letter Craft:** [cover-letter-craft.md](references/cover-letter-craft.md)

## Stage 1 — Diagnose (Read-Only Fit & Gap Audit First)

Before editing a single word, run deterministic scoring against the JD:

```bash
CLI=~/.gemini/config/plugins/job-apply-assistant/skills/resume-ats-tailor/scripts/resume_ats_audit.py

python3 "$CLI" score-fit \
  --resume /path/to/base_resume.pdf \
  --jd /path/to/jd.txt \
  --profile ~/.local/share/job-apply-assistant/profile.json

python3 "$CLI" audit-ats \
  --resume /path/to/base_resume.pdf \
  --jd /path/to/jd.txt
```

Present a concise **Requirements Gap Table** classifying every required JD skill into 3 buckets:
1. **`MATCHED` (Evidenced):** backed by an Experience/Project bullet in the base resume.
2. **`WORDING / LIST-ONLY GAP`:** present only in the Skills list (`listOnly`) or described under a synonym—can be substantiated truthfully only if confirmed in candidate history.
3. **`REAL GAP`:** absent from candidate history. **Ask at most 3–6 targeted gap questions** (harvesting true-but-unwritten experience once and saving confirmed answers to the user's profile/facts) — **never silently invent missing skills or metrics**. If core requirements have zero evidence, recommend skipping or honestly naming the gap.

## Stage 2 — Suggest & Tailor (Truthful, Interview-Defensible Edits)

- **Interview-Defensibility Rule:** Never list any language, tool, or metric the candidate cannot defend in a live technical probe.
- **Exact History Preservation:** Keep employers, job titles, schools, degrees, and date spans identical to ground truth. Never inflate titles (`Engineer` -> `Senior Engineer`).
- **Confidentiality Gate:** When `keep_current_work_confidential` is `true`, keep current-employer descriptions at the base resume's public abstraction level and honor `confidential_blocklist`.
- **Acronym + Full-Term Mirroring:** Where natural and truthful, spell out key terms once alongside their JD acronym (e.g., `Continuous Integration / Continuous Delivery (CI/CD)`).
- **XYZ / CAR Bullet Formula:** `[Strong Concrete Verb] + [What You Built/Did] + [Scale/Method] + [Verified Business/Technical Result]`. Limit bullet repetition to <=2 occurrences per keyword; target 18–28 words per bullet.
- **Role-Dynamic Section Order & Skills Priority:** Reorder Skills categories and select top-K relevant grounded projects to lead with what the target JD cares about most.

## Stage 3 — Deterministic Guardrails (Mandatory Before Export)

Run **both** deterministic gates on every tailored resume, cover letter, or open-ended ATS answer before compiling PDFs or pre-filling forms:

```bash
# 1. Anti-AI-slop, em-dash, passive-opener, placeholder & JD Echo-Trap check
python3 "$CLI" lint-voice \
  --file /path/to/draft.txt \
  --doc-type resume \
  --jd /path/to/jd.txt \
  --strict

# 2. Deterministic anti-fabrication whitelist check against source ground truth
python3 "$CLI" verify-grounding \
  --draft /path/to/draft.txt \
  --source /path/to/base_resume.pdf ~/.local/share/job-apply-assistant/profile.json \
  --strict
```

Fix every `FAIL` (and clear `WARN` findings where appropriate) before calling `overleaf_pdf.py render` + `check-ats` + PNG visual QA.

## Stage 4 — Post-Tailoring Audit Note

Whenever handing back a tailored resume or cover letter, always include a compact **Tailoring Choices** block:
1. **What changed:** top emphasized bullets, reordered skills, and mirrored keywords (with before -> after ATS coverage delta).
2. **Honest remaining gaps:** required/preferred JD skills deliberately left out to stay 100% truthful.
3. **Likely interview probes:** 2–3 technical/behavioral questions an interviewer will ask about the emphasized claims.

## Per-Job Full Document Pack Automation (`app_pack.py`)

For every target role, generate a complete customized pack (tailored resume + tailored cover letter + any auto-detected work-sample brief, references sheet, or technical statement) under `~/.local/share/job-apply-assistant/applications/YYYY-MM-DD_<company>_<role>/`:

```bash
PACK=~/.gemini/config/plugins/job-apply-assistant/skills/resume-ats-tailor/scripts/app_pack.py

# 1. Initialize folder, save sanitized JD snapshot, run baseline fit/ATS audit, detect required docs
python3 "$PACK" init-pack \
  --company "Northwind" --role "Backend Engineer" \
  --jd /path/to/inspected_job.json --base-resume /path/to/base_resume.pdf

# 2. Populate resume_input.json, cover_letter_input.json (and optional project_brief_input.json /
#    references_input.json / technical_statement_input.json) strictly from verified facts.

# 3. Run lint-voice + verify-grounding + Overleaf PDF compile + check-ats + PNG preview generation
python3 "$PACK" build-pack --pack-dir ~/.local/share/job-apply-assistant/applications/<folder> --strict
```

Inspect every PNG in `<pack_dir>/qa_pngs/` via `read_file` before attaching `<pack_dir>/pack_manifest.json`'s `batch_plan_attachments` to `open_prefill.py`.

## Cross-Application Skill Demand Analysis

To identify which missing skills keep recurring across target postings (for honest upskilling or profile additions):

```bash
python3 "$CLI" keyword-trends \
  --resume /path/to/base_resume.pdf \
  --jds ~/.local/share/job-apply-assistant/applications/
```
