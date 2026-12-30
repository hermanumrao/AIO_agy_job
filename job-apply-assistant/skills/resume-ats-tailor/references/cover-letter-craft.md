# Concise Teaser Cover Letter Craft

Load this reference whenever drafting a cover letter PDF (`cover_letter_overleaf.tex`) or an ATS "Additional Information / Cover Note" textarea.

## Structure (180–320 Words, 3–4 Short Paragraphs)

1. **Direct Hook (2–3 sentences):** Name the exact role and company, and lead immediately with the single strongest verified project or technical problem you solved that directly mirrors a core need in the JD. Never open with *"I am writing to express my strong interest..."* or *"I am thrilled to apply..."*.
2. **Concrete Evidence Story (1 short paragraph):** Walk through 1–2 verified, quantified achievements from the base resume/storybank—do **not** repeat the entire resume chronologically. Connect the mechanism ("how you built/fixed it") to the team's stack or scale.
3. **Why This Company (2–3 sentences, grounded only):** Cite 1–2 verified public facts from the JD or company research brief (product, engineering blog, open-source repo, architecture). Never invent flattery or unverified company claims.
4. **Honest Gap Handling (optional, 1 sentence):** If applying with one known non-blocker gap (e.g., adjacent tool), frame transferable ramp-up honestly without overclaiming.
5. **Clean Close (1–2 sentences):** Brief, low-pressure sign-off. Zero filler.

## Mandatory Pre-Export Checks

- Check exact `max_words` (both whitespace and hyphen-split) and `max_chars` with `overleaf_pdf.py count-words --strict` or `resume_ats_audit.py lint-voice`.
- Verify zero AI clichés, zero em-dashes (`—` / `--`), zero JD echo-traps, and zero unbacked metrics (`verify-grounding --strict`).
- For PDF cover letters: compile via `overleaf_pdf.py`, verify `pages == 1`, run `check-ats`, and visually inspect the rendered PNG via `read_file`.
