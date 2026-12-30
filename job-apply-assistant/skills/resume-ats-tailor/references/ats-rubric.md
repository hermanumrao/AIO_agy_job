# 3-Way Evaluation Rubric, ATS v3 `listOnly` Penalty & Platform Quirks

Never collapse a job evaluation into a single opaque match percentage. Separate every pre-apply assessment into **three transparent dimensions**:

## 1. Hard Knockout Gates (Anti-Misjudgment Score Caps)

Evaluate non-negotiable blockers first, quoting exact JD lines:
- Work authorization / visa sponsorship / citizenship / security clearance
- Mandatory years-of-experience floor (significantly above candidate history)
- Location / work-mode mismatch (e.g., remote-only when `remote_ok: false`, or on-site in an excluded city)
- Required spoken/written language proficiency

**Anti-Misjudgment Caps (enforced in `resume_ats_audit.py score-fit`):**
- `1` hard knockout fail -> holistic fit score capped at **79** (`C_SKIP_OR_VERIFY`).
- `>= 2` hard knockout fails -> holistic fit score capped at **59** (`C_SKIP_OR_VERIFY`).
- **Unknown != Negative:** When a JD omits salary, hybrid days, or sponsorship stance, never invent a penalty—place it explicitly under `needs_verification`.

## 2. ATS Compatibility & Keyword Evidence (`listOnly` Discount)

Modern AI-assisted screeners and recruiters distinguish between **skills proven in work bullets** vs. **bare Skills-list stuffing**:
- **Evidenced in Experience/Projects/Summary:** `1.0` full credit.
- **`listOnly` (present ONLY in Skills/Tools section, zero bullet proof):** `0.5` partial credit + warning to substantiate truthfully if the candidate actually used it on a real project.
- **Missing:** `0.0` credit -> classify as `WORDING GAP` (ask user) or `REAL GAP` (do not claim).
- **Boundary-Safe Matching:** Always preserve `C`, `C++`, `C#`, `.NET`, `Node.js`, `AI`, `ML`, `QA`, `SRE` without substring false positives (`react` must not match `reactive`; `ms` must not match `systems`; `ba` must not match `backend`).

## 3. ATS Platform Behavior Awareness

| ATS Portal | Screening Behavior | Practical Formatting Priority |
|---|---|---|
| **Workday / Taleo / iCIMS** | Strict literal parsing & form autofill extraction. | Use `resume_ats_classic` (zero tables, single column, standard headings, explicit full URLs, no ligatures). |
| **Greenhouse / Lever / Ashby** | Primarily human recruiter 6–8 second scan + keyword search filters. | Front-load top 2 relevant projects/roles, bold lead-in outcomes, clean 1-page density (<=2 pages for 7+ YOE). |

## Triage Buckets

- **`A_APPLY_NOW`:** Fit >= 78, zero hard knockouts, zero missing required skills -> ready to apply with base or light tailoring.
- **`B_TAILOR_FIRST`:** Fit 55–77 or minor wording/`listOnly` gaps -> run surgical tailoring + grounding check before applying.
- **`C_SKIP_OR_VERIFY`:** Fit < 55 or >=1 hard knockout -> skip unless the user explicitly overrides after reviewing exact blockers.
