---
name: overleaf-pdf-editor
description: >-
  Create, render, compile, edit, convert, ATS-verify, and visually inspect
  Overleaf-compatible LaTeX documents (.tex, project directories, .zip bundles)
  and PDF files (resumes, ATS-classic single-column resumes, tailored cover
  letters, technical reports, merge/split/rotate/watermark/compress, and
  DOCX/ODT/HTML/TXT conversions). Use whenever generating tailored application
  PDFs, building Overleaf LaTeX projects, checking PDF ATS readability, or
  manipulating existing PDFs.
---

# Overleaf & PDF Editor

Produce Overleaf-compatible, ATS-parseable LaTeX documents and visually verified PDFs without auxiliary clutter or layout defects.

- **Helper CLI:** [overleaf_pdf.py](scripts/overleaf_pdf.py)
- **Templates (all include `\pdfgentounicode=1`, `\DisableLigatures`, `\hyphenpenalty=10000`, `\widowpenalty=10000`, `\clubpenalty=10000`):**
  - [resume_ats_classic.tex](templates/resume_ats_classic.tex) *(Recommended for strict ATS portals — table-free linear flow + customizable `section_order`)*
  - [resume_overleaf.tex](templates/resume_overleaf.tex) *(Clean modern single-column Overleaf resume)*
  - [cover_letter_overleaf.tex](templates/cover_letter_overleaf.tex)
  - [project_brief_overleaf.tex](templates/project_brief_overleaf.tex) *(1–2 page Portfolio / Technical Case Studies / Work Samples sheet)*
  - [references_overleaf.tex](templates/references_overleaf.tex) *(1-page Professional References sheet — strictly user-confirmed contacts only)*
  - [article_report_overleaf.tex](templates/article_report_overleaf.tex) *(Technical statement / writing sample / engineering report)*

## Privacy & Runtime Rules

1. **Zero PII in plugin files:** Never write real candidate details into the plugin directory. Store inputs, rendered `.tex`, `.pdf`, `.zip`, and QA `.png` files under `~/.local/share/job-apply-assistant/resumes/` or `~/.local/share/job-apply-assistant/tmp/` with `--chmod 0600`.
2. **Preferred Python:** Use `~/.local/share/job-apply-assistant/.venv/bin/python` (or `python3`; Poppler/Ghostscript CLI fallbacks work automatically when `pypdf` is absent).
3. **Standard filenames:** Prefer clean portal-safe filenames without spaces, e.g., `LastnameFirstname_Role_Company_YYYYMM.pdf`.
4. **Toolchain check:** Run `overleaf_pdf.py check-tools` when unsure which engines (`pdflatex`, `lualatex`, `pdftoppm`, `pdfinfo`, `pdftotext`, `pdffonts`, `gs`, `soffice`) are installed.

## 1. Render Overleaf `.tex` Templates from JSON

`render` escapes all LaTeX special characters (`& % $ # _ { } ~ ^ \ < > |`) in a single pass, verifies zero unresolved `{{PLACEHOLDER}}` tokens, supports optional `section_order` (e.g., `["summary", "experience", "projects", "skills", "education"]`) in `resume_ats_classic`, supports locale-aware `paper` (`"letterpaper"` for US/Canada, `"a4paper"` for EU/India/UK/APAC), and supports bounded `--fit-pages 1` autofit (progressively tightens margin/font without silently dropping any candidate skill or bullet!).

```bash
CLI=~/.gemini/config/plugins/job-apply-assistant/skills/overleaf-pdf-editor/scripts/overleaf_pdf.py

python3 "$CLI" render \
  --template resume_ats_classic \
  --json /path/to/content.json \
  --out /path/to/resume.tex \
  --bundle-zip /path/to/resume_overleaf.zip \
  --compile-pdf /path/to/resume.pdf \
  --fit-pages 1 \
  --png-dir /path/to/qa_pngs \
  --dpi 150 \
  --chmod 0600
```

### Supported JSON Fields (Resume)

- `paper` (`letterpaper` | `a4paper`), `font_size` (`10pt` | `11pt` | `12pt`), `margin` (`0.55in`), `accent_rgb` (`"24,64,120"`), `section_order` (array of `"summary"`, `"experience"`, `"projects"`, `"education"`, `"skills"`, `"extra"`).
- `full_name`, `headline`, `location`, `phone`, `email`, `links` (dict or list of `{label, url}` — always include explicit `https://` URLs).
- `summary`, `experience[]` (`company`, `role`, `location`, `dates`, `bullets[]`), `projects[]` (`name`, `url`, `tech`, `dates`, `bullets[]`), `education[]` (`school`, `degree`, `field`, `gpa`, `location`, `dates`, `highlights[]`), `skills` (categorized dict or list), `extra_sections[]`.

## 2. Compile Existing `.tex`, Overleaf Directory, or `.zip`

```bash
python3 "$CLI" compile /path/to/overleaf_export.zip \
  --main main.tex --engine pdflatex --passes 2 \
  --out /path/to/output.pdf --png-dir /path/to/qa_pngs --chmod 0600
```

## 3. Mandatory Deterministic ATS Check & Visual PNG QA

Before handing off **any** generated or edited application PDF:

1. **Deterministic ATS PDF Check (`check-ats`):** Confirms extractable text layer (not image-only), zero ligature corruption (`fi`/`fl`/`ff`), zero Type 3 bitmap fonts, clickable URI links, zero unresolved placeholders (`{{...}}`, `[TBD]`, `XX%`), and warns on sparse last-page spillover (<6 lines on page 2+):
   ```bash
   python3 "$CLI" check-ats /path/to/resume.pdf --strict
   ```
2. **Word / Character Limits (when applicable):**
   ```bash
   python3 "$CLI" count-words --file /path/to/cover_letter.pdf --max-words 350 --strict
   ```
3. **Mandatory Visual PNG Inspection:** Render PNG previews (`--png-dir` or `render-pages`) and inspect **every** page directly with `read_file` to verify clean typography, balanced whitespace, zero clipped margins, and exact adherence to page budget. If spillover persists after `--fit-pages`, tighten verbose bullets (never drop required JD skills!) and re-verify.

## 4. PDF Editing & Conversion Quick Reference

- `info <pdf>` — page count, size, metadata
- `extract-text <pdf> [--pages 1-2] [--out text.txt]`
- `render-pages <pdf> --out-dir ./qa_pngs --dpi 150 --chmod 0600`
- `merge a.pdf b.pdf --out combined.pdf --chmod 0600`
- `split <pdf> --pages 1,3-last --out selected.pdf` (or `--every-page --out-dir ./pages`)
- `rotate <pdf> --angle 90 --pages 1 --out rotated.pdf`
- `watermark <pdf> --text "DRAFT" --position diagonal --out wm.pdf`
- `compress <pdf> --preset ebook --out compact.pdf`
- `convert draft.docx --out draft.pdf` (requires LibreOffice `soffice`)
