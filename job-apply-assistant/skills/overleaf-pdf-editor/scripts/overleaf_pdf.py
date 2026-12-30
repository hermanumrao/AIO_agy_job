#!/usr/bin/env python3
"""Overleaf-compatible LaTeX template renderer, compiler, and PDF editor CLI.

Supports:
- Rendering Overleaf-ready .tex templates from JSON with full single-pass
  LaTeX special-character escaping (& % $ # _ { } ~ ^ \\ and < > | symbols).
- Compiling standalone .tex files, Overleaf project directories, or .zip
  exports with 2-pass pdflatex/lualatex/xelatex, aux cleanup, pdfinfo page
  reporting, and pdftoppm PNG preview generation.
- Inspecting and editing PDFs (info, extract-text, render-pages, merge, split,
  rotate, watermark, compress via gs, convert docx/odt/html/txt via soffice,
  word/char limit checks) using pypdf with graceful fallback to Poppler and
  Ghostscript CLI tools.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import Any

try:
    import pypdf
    from pypdf import PdfReader, PdfWriter
    HAS_PYPDF = True
except ImportError:
    pypdf = None  # type: ignore[assignment]
    PdfReader = None  # type: ignore[assignment,misc]
    PdfWriter = None  # type: ignore[assignment,misc]
    HAS_PYPDF = False

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
TEMPLATES_DIR = SKILL_DIR / "templates"

BUILTIN_TEMPLATES = {
    "resume": TEMPLATES_DIR / "resume_overleaf.tex",
    "resume_overleaf": TEMPLATES_DIR / "resume_overleaf.tex",
    "resume_overleaf.tex": TEMPLATES_DIR / "resume_overleaf.tex",
    "resume_ats_classic": TEMPLATES_DIR / "resume_ats_classic.tex",
    "resume_ats_classic.tex": TEMPLATES_DIR / "resume_ats_classic.tex",
    "ats_classic": TEMPLATES_DIR / "resume_ats_classic.tex",
    "resume_classic": TEMPLATES_DIR / "resume_ats_classic.tex",
    "cover_letter": TEMPLATES_DIR / "cover_letter_overleaf.tex",
    "cover_letter_overleaf": TEMPLATES_DIR / "cover_letter_overleaf.tex",
    "cover_letter_overleaf.tex": TEMPLATES_DIR / "cover_letter_overleaf.tex",
    "article_report": TEMPLATES_DIR / "article_report_overleaf.tex",
    "article_report_overleaf": TEMPLATES_DIR / "article_report_overleaf.tex",
    "article_report_overleaf.tex": TEMPLATES_DIR / "article_report_overleaf.tex",
    "article": TEMPLATES_DIR / "article_report_overleaf.tex",
    "report": TEMPLATES_DIR / "article_report_overleaf.tex",
    "project_brief": TEMPLATES_DIR / "project_brief_overleaf.tex",
    "project_brief_overleaf": TEMPLATES_DIR / "project_brief_overleaf.tex",
    "project_brief_overleaf.tex": TEMPLATES_DIR / "project_brief_overleaf.tex",
    "portfolio_brief": TEMPLATES_DIR / "project_brief_overleaf.tex",
    "references": TEMPLATES_DIR / "references_overleaf.tex",
    "references_overleaf": TEMPLATES_DIR / "references_overleaf.tex",
    "references_overleaf.tex": TEMPLATES_DIR / "references_overleaf.tex",
}

LATEX_SPECIAL_MAP = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "<": r"\textless{}",
    ">": r"\textgreater{}",
    "|": r"\textbar{}",
    "\u00a0": "~",
    "•": r"\textbullet{}",
    "₹": "INR ",
    "€": "EUR ",
    "£": r"\pounds{}",
    "→": r"$\rightarrow$",
    "≥": r"$\geq$",
    "≤": r"$\leq$",
    "×": r"$\times$",
    "—": "---",
    "–": "--",
    "’": "'",
    "‘": "`",
    "”": "''",
    "“": "``",
    "…": r"\ldots{}",
}

_LATEX_ESCAPE_RE = re.compile(
    "|".join(re.escape(k) for k in sorted(LATEX_SPECIAL_MAP, key=len, reverse=True))
)

_URL_ESCAPE_MAP = {
    "\\": r"\\",
    "&": r"\&",
    "%": r"\%",
    "#": r"\#",
    "{": r"\{",
    "}": r"\}",
    " ": "%20",
}
_URL_ESCAPE_RE = re.compile("|".join(re.escape(k) for k in _URL_ESCAPE_MAP))

_PLACEHOLDER_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")

CLI_TOOLS = (
    "pdflatex",
    "lualatex",
    "xelatex",
    "bibtex",
    "pdftoppm",
    "pdfinfo",
    "pdftotext",
    "pdfunite",
    "gs",
    "soffice",
)


def escape_latex(value: Any, preserve_newlines: bool = False) -> str:
    """Escape LaTeX special characters (& % $ # _ { } ~ ^ \\ and < > |) in a single pass."""
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    if preserve_newlines:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
        escaped_paragraphs = []
        for para in paragraphs:
            collapsed = re.sub(r"[ \t]*\n[ \t]*", " ", para).strip()
            escaped_paragraphs.append(_LATEX_ESCAPE_RE.sub(lambda m: LATEX_SPECIAL_MAP[m.group(0)], collapsed))
        return "\n\n".join(escaped_paragraphs)
    collapsed = re.sub(r"\s*\n\s*", " ", text).strip()
    return _LATEX_ESCAPE_RE.sub(lambda m: LATEX_SPECIAL_MAP[m.group(0)], collapsed)


def escape_url(url: str) -> str:
    """Escape characters that break hyperref's \\href{URL}{LABEL} argument."""
    clean = re.sub(r"\s+", "", str(url or "").strip())
    return _URL_ESCAPE_RE.sub(lambda m: _URL_ESCAPE_MAP[m.group(0)], clean)


def _format_link(label: str, url: str) -> str:
    clean_url = str(url or "").strip()
    clean_label = str(label or "").strip() or clean_url
    if not clean_url:
        return escape_latex(clean_label)
    return rf"\href{{{escape_url(clean_url)}}}{{{escape_latex(clean_label)}}}"


def _short_url_label(url: str) -> str:
    label = re.sub(r"^https?://(www\.)?", "", url.strip()).rstrip("/")
    return label or url


def _parse_chmod(mode_str: str | None) -> int | None:
    if not mode_str:
        return None
    cleaned = mode_str.strip()
    if cleaned.startswith("0o") or cleaned.startswith("0O"):
        cleaned = cleaned[2:]
    if not re.fullmatch(r"[0-7]{3,4}", cleaned):
        raise ValueError(f"Invalid octal chmod mode: {mode_str!r}")
    return int(cleaned, 8)


def _apply_chmod(path: Path, mode: int | None) -> None:
    if mode is not None and path.exists():
        os.chmod(path, mode)


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _atomic_write_bytes(dest: Path, data: bytes, chmod_mode: int | None = None) -> None:
    _ensure_parent(dest)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.stem}_", suffix=dest.suffix, dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if chmod_mode is not None:
            os.chmod(tmp_path, chmod_mode)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_copy_file(src: Path, dest: Path, chmod_mode: int | None = None) -> None:
    _ensure_parent(dest)
    if src.resolve() == dest.resolve():
        if chmod_mode is not None:
            os.chmod(dest, chmod_mode)
        return
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.stem}_", suffix=dest.suffix, dir=str(dest.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copyfile(src, tmp_path)
        if chmod_mode is not None:
            os.chmod(tmp_path, chmod_mode)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _choose_backend(requested: str, op: str) -> str:
    if requested == "pypdf":
        if not HAS_PYPDF:
            raise RuntimeError(f"pypdf backend requested for '{op}', but pypdf is not installed.")
        return "pypdf"
    if requested == "cli":
        return "cli"
    if op == "compress":
        return "cli" if shutil.which("gs") else ("pypdf" if HAS_PYPDF else "cli")
    return "pypdf" if HAS_PYPDF else "cli"


def _run_cmd(
    cmd: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def parse_page_spec(spec: str, total_pages: int) -> list[int]:
    """Parse 1-based page specification like '1,3-5,last' into ordered 1-based page numbers."""
    if total_pages < 1:
        raise ValueError("PDF has zero pages.")
    pages: list[int] = []
    for raw_part in spec.split(","):
        part = raw_part.strip().lower()
        if not part:
            continue
        if part == "last":
            pages.append(total_pages)
            continue
        if "-" in part:
            start_s, end_s = [x.strip() for x in part.split("-", 1)]
            start = total_pages if start_s == "last" else int(start_s)
            end = total_pages if end_s == "last" else int(end_s)
            if start < 1 or end < 1 or start > total_pages or end > total_pages:
                raise ValueError(f"Page range {part!r} out of bounds (1..{total_pages}).")
            step = 1 if start <= end else -1
            pages.extend(range(start, end + step, step))
        else:
            num = int(part)
            if num < 1 or num > total_pages:
                raise ValueError(f"Page number {num} out of bounds (1..{total_pages}).")
            pages.append(num)
    if not pages:
        raise ValueError(f"Empty page specification: {spec!r}")
    return pages


def _word_and_char_stats(text: str) -> dict[str, int]:
    """Count whitespace words, hyphen-split words (matching open_prefill.py), and chars."""
    ws_words = len(text.split())
    hyphen_words = len(re.findall(r"[^\s\-—–]+", text))
    return {
        "word_count_whitespace": ws_words,
        "word_count_hyphen_split": hyphen_words,
        "char_count": len(text),
        "char_count_no_newlines": len(text.replace("\n", "").replace("\r", "")),
    }


# ---------------------------------------------------------------------------
# Template rendering helpers
# ---------------------------------------------------------------------------


def _resolve_template(template_arg: str) -> Path:
    key = template_arg.strip()
    if key in BUILTIN_TEMPLATES:
        p = BUILTIN_TEMPLATES[key]
        if p.exists():
            return p
    p = Path(key).expanduser()
    if p.exists():
        return p
    rel = TEMPLATES_DIR / key
    if rel.exists():
        return rel
    raise FileNotFoundError(
        f"Template not found: {template_arg!r}. Built-in templates: resume_overleaf, cover_letter_overleaf, article_report_overleaf."
    )


def _validated_paper_size(raw: Any, default: str = "letterpaper") -> str:
    val = str(raw or default).strip().lower()
    mapping = {
        "letter": "letterpaper",
        "letterpaper": "letterpaper",
        "a4": "a4paper",
        "a4paper": "a4paper",
        "legal": "legalpaper",
        "legalpaper": "legalpaper",
    }
    return mapping.get(val, default)


def _validated_font_size(raw: Any, default: str = "10pt") -> str:
    val = str(raw or default).strip().lower()
    if val in {"10", "11", "12"}:
        val = f"{val}pt"
    return val if val in {"10pt", "11pt", "12pt"} else default


def _validated_margin(raw: Any, default: str = "0.55in") -> str:
    val = str(raw or default).strip()
    return val if re.fullmatch(r"\d+(?:\.\d+)?(?:in|cm|mm|pt)", val) else default


def _validated_rgb(raw: Any, default: str = "24,64,120") -> str:
    if isinstance(raw, (list, tuple)) and len(raw) == 3:
        parts = raw
    elif isinstance(raw, str):
        parts = [x.strip() for x in raw.split(",")]
    else:
        return default
    if len(parts) != 3:
        return default
    try:
        nums = [int(x) for x in parts]
    except ValueError:
        return default
    if all(0 <= n <= 255 for n in nums):
        return f"{nums[0]},{nums[1]},{nums[2]}"
    return default


def _build_contact_items(data: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    if data.get("location"):
        parts.append(escape_latex(data["location"]))
    if data.get("phone"):
        phone_s = str(data["phone"]).strip()
        tel_href = re.sub(r"[^+\d]", "", phone_s)
        if tel_href:
            parts.append(rf"\href{{tel:{tel_href}}}{{{escape_latex(phone_s)}}}")
        else:
            parts.append(escape_latex(phone_s))
    if data.get("email"):
        email_s = str(data["email"]).strip()
        parts.append(rf"\href{{mailto:{escape_url(email_s)}}}{{{escape_latex(email_s)}}}")

    brand_labels = {"github": "GitHub", "linkedin": "LinkedIn"}
    links = data.get("links")
    if isinstance(links, dict):
        for k, v in links.items():
            if not v:
                continue
            url = str(v).strip()
            short = _short_url_label(url)
            kl = str(k).lower()
            if kl in ("portfolio", "website", "other") or short.lower().startswith(f"{kl}.com"):
                label = short
            else:
                brand = brand_labels.get(kl, str(k).capitalize())
                label = f"{brand}: {short}"
            parts.append(_format_link(label, url))
    elif isinstance(links, list):
        for item in links:
            if isinstance(item, dict) and item.get("url"):
                url = str(item["url"]).strip()
                label = str(item.get("label") or _short_url_label(url))
                parts.append(_format_link(label, url))
            elif isinstance(item, str) and item.strip():
                url = item.strip()
                parts.append(_format_link(_short_url_label(url), url))
    return parts


def _render_bullet_list(items: Any) -> str:
    if not items:
        return ""
    if isinstance(items, str):
        items = [items]
    lines = [r"\begin{itemize}[leftmargin=1.2em, itemsep=1pt, parsep=0pt, topsep=2pt]"]
    for item in items:
        if item is None:
            continue
        text = str(item).strip()
        if text:
            lines.append(rf"  \resitem{{{escape_latex(text)}}}")
    lines.append(r"\end{itemize}")
    return "\n".join(lines) if len(lines) > 2 else ""


def _render_resume_blocks(data: dict[str, Any]) -> dict[str, str]:
    full_name = str(data.get("full_name") or data.get("name") or "").strip()
    headline = str(data.get("headline") or "").strip()
    contact_items = _build_contact_items(data)

    headline_block = rf"{{\normalsize\itshape {escape_latex(headline)}}} \\[3pt]" if headline else ""
    contact_line = r" \textbar\ ".join(rf"\mbox{{{item}}}" for item in contact_items)

    # Summary
    summary = data.get("summary")
    summary_block = ""
    if isinstance(summary, list):
        summary = " ".join(str(x).strip() for x in summary if str(x).strip())
    if isinstance(summary, str) and summary.strip():
        summary_block = "\\section*{Summary}\n{\\small " + escape_latex(summary, preserve_newlines=True) + "}\n"

    # Experience
    exp_list = data.get("experience") or []
    exp_block = ""
    if isinstance(exp_list, list) and exp_list:
        chunks = [r"\section*{Experience}"]
        for entry in exp_list:
            if not isinstance(entry, dict):
                continue
            role = escape_latex(entry.get("role") or entry.get("title") or "")
            company = escape_latex(entry.get("company") or entry.get("organization") or "")
            loc = escape_latex(entry.get("location") or "")
            dates = escape_latex(
                entry.get("dates")
                or entry.get("date")
                or entry.get("period")
                or " -- ".join(x for x in [str(entry.get("start") or "").strip(), str(entry.get("end") or "").strip()] if x)
            )
            chunks.append(rf"\ressubheading{{{company}}}{{{dates}}}{{{role}}}{{{loc}}}")
            bullets = _render_bullet_list(entry.get("bullets") or entry.get("highlights") or [])
            if bullets:
                chunks.append(bullets)
        if len(chunks) > 1:
            exp_block = "\n".join(chunks) + "\n"

    # Projects
    proj_list = data.get("projects") or []
    proj_block = ""
    if isinstance(proj_list, list) and proj_list:
        chunks = [r"\section*{Projects}"]
        for proj in proj_list:
            if not isinstance(proj, dict):
                continue
            pname = str(proj.get("name") or proj.get("title") or "").strip()
            purl = str(proj.get("url") or "").strip()
            name_tex = _format_link(pname, purl) if purl else escape_latex(pname)
            tech = proj.get("tech") or proj.get("stack") or proj.get("subtitle") or ""
            if isinstance(tech, list):
                tech = ", ".join(str(x).strip() for x in tech if str(x).strip())
            dates = escape_latex(proj.get("dates") or proj.get("date") or "")
            chunks.append(rf"\resproject{{{name_tex}}}{{{escape_latex(tech)}}}{{{dates}}}")
            bullets = _render_bullet_list(proj.get("bullets") or proj.get("highlights") or [])
            if bullets:
                chunks.append(bullets)
        if len(chunks) > 1:
            proj_block = "\n".join(chunks) + "\n"

    # Education
    edu_list = data.get("education") or []
    edu_block = ""
    if isinstance(edu_list, list) and edu_list:
        chunks = [r"\section*{Education}"]
        for edu in edu_list:
            if not isinstance(edu, dict):
                continue
            school = escape_latex(edu.get("school") or edu.get("institution") or "")
            loc = escape_latex(edu.get("location") or "")
            degree = str(edu.get("degree") or "").strip()
            field = str(edu.get("field") or edu.get("field_of_study") or "").strip()
            deg_str = f"{degree} in {field}" if degree and field else (degree or field)
            if edu.get("gpa"):
                deg_str = f"{deg_str} (GPA: {edu['gpa']})" if deg_str else f"GPA: {edu['gpa']}"
            dates = escape_latex(
                edu.get("dates")
                or edu.get("date")
                or " -- ".join(x for x in [str(edu.get("start") or "").strip(), str(edu.get("end") or "").strip()] if x)
            )
            chunks.append(rf"\resedu{{{school}}}{{{dates}}}{{{escape_latex(deg_str)}}}{{{loc}}}")
            details = _render_bullet_list(edu.get("highlights") or edu.get("details") or [])
            if details:
                chunks.append(details)
        if len(chunks) > 1:
            edu_block = "\n".join(chunks) + "\n"

    # Skills
    skills = data.get("skills")
    skills_block = ""
    if isinstance(skills, dict) and skills:
        rows = []
        for cat, vals in skills.items():
            val_s = ", ".join(str(x).strip() for x in vals if str(x).strip()) if isinstance(vals, list) else str(vals or "").strip()
            if val_s:
                rows.append(rf"\textbf{{{escape_latex(cat)}:}} {escape_latex(val_s)} \\")
        if rows:
            skills_block = "\\section*{Technical Skills}\n{\\small\n" + "\n".join(rows) + "\n}\n"
    elif isinstance(skills, list) and skills:
        rows = []
        for entry in skills:
            if isinstance(entry, dict):
                cat = entry.get("category") or entry.get("name") or "Skills"
                vals = entry.get("items") or entry.get("values") or ""
                val_s = ", ".join(str(x).strip() for x in vals if str(x).strip()) if isinstance(vals, list) else str(vals or "").strip()
                if val_s:
                    rows.append(rf"\textbf{{{escape_latex(cat)}:}} {escape_latex(val_s)} \\")
            elif str(entry).strip():
                rows.append(escape_latex(str(entry).strip()) + r" \\")
        if rows:
            skills_block = "\\section*{Technical Skills}\n{\\small\n" + "\n".join(rows) + "\n}\n"

    # Extra sections
    extra = data.get("extra_sections") or []
    extra_chunks = []
    if isinstance(extra, list):
        for sec in extra:
            if not isinstance(sec, dict) or not sec.get("title"):
                continue
            sec_lines = [rf"\section*{{{escape_latex(sec['title'])}}}"]
            if sec.get("paragraphs"):
                paras = sec["paragraphs"] if isinstance(sec["paragraphs"], list) else [sec["paragraphs"]]
                for p in paras:
                    if str(p).strip():
                        sec_lines.append(r"{\small " + escape_latex(p, preserve_newlines=True) + "}\n")
            bullets = _render_bullet_list(sec.get("items") or sec.get("bullets") or [])
            if bullets:
                sec_lines.append(bullets)
            if len(sec_lines) > 1:
                extra_chunks.append("\n".join(sec_lines))
    extra_block = "\n".join(extra_chunks) + ("\n" if extra_chunks else "")

    block_map = {
        "summary": summary_block,
        "experience": exp_block,
        "projects": proj_block,
        "education": edu_block,
        "skills": skills_block,
        "extra": extra_block,
        "extra_sections": extra_block,
    }
    raw_order = data.get("section_order") or ["summary", "experience", "projects", "education", "skills", "extra"]
    ordered_chunks: list[str] = []
    used_keys: set[str] = set()
    for sec_key in raw_order:
        k = str(sec_key).strip().lower()
        canonical = "extra" if k == "extra_sections" else k
        if canonical in used_keys:
            continue
        used_keys.add(canonical)
        val = block_map.get(canonical, "")
        if val:
            ordered_chunks.append(val)
    for fallback_k in ("summary", "experience", "projects", "education", "skills", "extra"):
        if fallback_k not in used_keys and block_map.get(fallback_k):
            ordered_chunks.append(block_map[fallback_k])
    ordered_sections_block = "\n".join(ordered_chunks)

    return {
        "PAPER_SIZE": _validated_paper_size(data.get("paper"), "letterpaper"),
        "FONT_SIZE": _validated_font_size(data.get("font_size"), "10pt"),
        "MARGIN": _validated_margin(data.get("margin"), "0.55in"),
        "ACCENT_RGB": _validated_rgb(data.get("accent_rgb"), "24,64,120"),
        "PDF_TITLE": escape_latex(data.get("pdf_title") or (f"{full_name} - Resume" if full_name else "Resume")),
        "PDF_AUTHOR": escape_latex(full_name),
        "FULL_NAME": escape_latex(full_name),
        "HEADLINE_BLOCK": headline_block,
        "CONTACT_LINE": contact_line,
        "SUMMARY_BLOCK": summary_block,
        "EXPERIENCE_BLOCK": exp_block,
        "PROJECTS_BLOCK": proj_block,
        "EDUCATION_BLOCK": edu_block,
        "SKILLS_BLOCK": skills_block,
        "EXTRA_SECTIONS_BLOCK": extra_block,
        "ORDERED_SECTIONS_BLOCK": ordered_sections_block,
    }


def _render_cover_letter_blocks(data: dict[str, Any]) -> dict[str, str]:
    full_name = str(data.get("full_name") or data.get("name") or "").strip()
    headline = str(data.get("headline") or "").strip()
    contact_items = _build_contact_items(data)

    headline_block = rf"{{\normalsize\itshape {escape_latex(headline)}}} \\[3pt]" if headline else ""
    contact_line = r" \textbar\ ".join(rf"\mbox{{{item}}}" for item in contact_items)

    date_str = str(data.get("date") or dt.date.today().strftime("%B %d, %Y")).strip()

    recipient_lines: list[str] = []
    rec = data.get("recipient")
    if isinstance(rec, dict):
        for key in ("name", "title", "company", "location", "address"):
            if rec.get(key):
                recipient_lines.append(escape_latex(rec[key]))
    elif isinstance(rec, str) and rec.strip():
        recipient_lines = [escape_latex(line) for line in rec.splitlines() if line.strip()]
    else:
        for key in ("hiring_manager", "company", "recipient_location"):
            if data.get(key):
                recipient_lines.append(escape_latex(data[key]))
    recipient_block = " \\\\\n".join(recipient_lines) + ("\n" if recipient_lines else "")

    subject = str(data.get("subject") or "").strip()
    if not subject and (data.get("role") or data.get("company")):
        role = str(data.get("role") or "").strip()
        company = str(data.get("company") or "").strip()
        job_id = str(data.get("job_id") or "").strip()
        subject = f"Application for {role}" if role else "Application"
        if company:
            subject += f" at {company}"
        if job_id:
            subject += f" ({job_id})"
    subject_block = rf"\textbf{{Re: {escape_latex(subject)}}}\par\vspace{{4pt}}" if subject else ""

    salutation = escape_latex(data.get("salutation") or "Dear Hiring Team,")
    raw_body = data.get("paragraphs") if data.get("paragraphs") is not None else data.get("body", [])
    if isinstance(raw_body, list):
        paras = [escape_latex(p, preserve_newlines=True) for p in raw_body if str(p or "").strip()]
        body_tex = "\n\n".join(paras)
    else:
        body_tex = escape_latex(raw_body or "", preserve_newlines=True)

    closing = escape_latex(data.get("closing") or "Sincerely,")
    signature_name = escape_latex(data.get("signature") or full_name)

    return {
        "PAPER_SIZE": _validated_paper_size(data.get("paper"), "letterpaper"),
        "FONT_SIZE": _validated_font_size(data.get("font_size"), "11pt"),
        "MARGIN": _validated_margin(data.get("margin"), "0.85in"),
        "ACCENT_RGB": _validated_rgb(data.get("accent_rgb"), "24,64,120"),
        "PDF_TITLE": escape_latex(data.get("pdf_title") or (f"{full_name} - Cover Letter" if full_name else "Cover Letter")),
        "PDF_AUTHOR": escape_latex(full_name),
        "FULL_NAME": escape_latex(full_name),
        "HEADLINE_BLOCK": headline_block,
        "CONTACT_LINE": contact_line,
        "DATE": escape_latex(date_str),
        "RECIPIENT_BLOCK": recipient_block,
        "SUBJECT_BLOCK": subject_block,
        "SALUTATION": salutation,
        "BODY_PARAGRAPHS": body_tex,
        "CLOSING": closing,
        "SIGNATURE_NAME": signature_name,
    }


def _render_report_table(table: dict[str, Any]) -> str:
    headers = table.get("headers") or []
    rows = table.get("rows") or []
    if not headers and not rows:
        return ""
    ncols = len(headers) if headers else max((len(r) for r in rows), default=0)
    if ncols < 1:
        return ""
    col_spec = " ".join(["X"] * ncols)
    lines = [r"\begin{center}"]
    if table.get("caption"):
        lines.append(rf"\textbf{{{escape_latex(table['caption'])}}} \\[4pt]")
    lines.append(rf"\begin{{tabularx}}{{\textwidth}}{{@{{}} {col_spec} @{{}}}}")
    lines.append(r"\toprule")
    if headers:
        lines.append(" & ".join(rf"\textbf{{{escape_latex(h)}}}" for h in headers) + r" \\")
        lines.append(r"\midrule")
    for row in rows:
        padded = list(row) + [""] * max(0, ncols - len(row))
        lines.append(" & ".join(escape_latex(c) for c in padded[:ncols]) + r" \\")
    lines.append(r"\bottomrule")
    lines.append(r"\end{tabularx}")
    lines.append(r"\end{center}")
    return "\n".join(lines)


def _render_report_section(sec: dict[str, Any], cmd: str = "section") -> str:
    lines = [rf"\{cmd}{{{escape_latex(sec.get('title') or 'Untitled Section')}}}"]
    paras = sec.get("paragraphs")
    if isinstance(paras, str) and paras.strip():
        lines.append(escape_latex(paras, preserve_newlines=True))
    elif isinstance(paras, list):
        for p in paras:
            if str(p or "").strip():
                lines.append(escape_latex(p, preserve_newlines=True))
    bullets = sec.get("bullets") or sec.get("items")
    if isinstance(bullets, list) and bullets:
        lines.append(r"\begin{itemize}[leftmargin=1.4em, itemsep=2pt]")
        for b in bullets:
            if str(b or "").strip():
                lines.append(rf"  \item {escape_latex(b)}")
        lines.append(r"\end{itemize}")
    callout = sec.get("callout")
    if isinstance(callout, dict) and callout.get("text"):
        ctitle = escape_latex(callout.get("title") or "Note")
        ctext = escape_latex(callout["text"], preserve_newlines=True)
        lines.append(rf"\par\vspace{{4pt}}\noindent\fbox{{\parbox{{\dimexpr\textwidth-2\fboxsep-2\fboxrule\relax}}{{\textbf{{\color{{accent}}{ctitle}:}} {ctext}}}}}\par\vspace{{4pt}}")
    elif isinstance(callout, str) and callout.strip():
        lines.append(rf"\par\vspace{{4pt}}\noindent\fbox{{\parbox{{\dimexpr\textwidth-2\fboxsep-2\fboxrule\relax}}{{{escape_latex(callout, preserve_newlines=True)}}}}}\par\vspace{{4pt}}")
    if isinstance(sec.get("table"), dict):
        tbl = _render_report_table(sec["table"])
        if tbl:
            lines.append(tbl)
    for sub in sec.get("subsections") or []:
        if isinstance(sub, dict) and cmd == "section":
            lines.append(_render_report_section(sub, cmd="subsection"))
    return "\n\n".join(lines)


def _render_report_blocks(data: dict[str, Any]) -> dict[str, str]:
    title = str(data.get("title") or "Technical Report").strip()
    subtitle = str(data.get("subtitle") or "").strip()
    author = str(data.get("author") or "").strip()
    date_str = str(data.get("date") or dt.date.today().strftime("%B %d, %Y")).strip()

    subtitle_block = rf"{{\large\itshape {escape_latex(subtitle)}}} \\[6pt]" if subtitle else ""
    abstract = str(data.get("abstract") or "").strip()
    abstract_block = (
        "\\begin{abstract}\n" + escape_latex(abstract, preserve_newlines=True) + "\n\\end{abstract}\n\\vspace{6pt}\n"
        if abstract
        else ""
    )
    toc_block = "\\tableofcontents\n\\vspace{10pt}\n" if data.get("toc") else ""

    sec_chunks = []
    for sec in data.get("sections") or []:
        if isinstance(sec, dict):
            sec_chunks.append(_render_report_section(sec, cmd="section"))
    sections_block = "\n\n".join(sec_chunks) + ("\n" if sec_chunks else "")

    return {
        "PAPER_SIZE": _validated_paper_size(data.get("paper"), "a4paper"),
        "FONT_SIZE": _validated_font_size(data.get("font_size"), "11pt"),
        "MARGIN": _validated_margin(data.get("margin"), "0.9in"),
        "ACCENT_RGB": _validated_rgb(data.get("accent_rgb"), "24,64,120"),
        "PDF_TITLE": escape_latex(data.get("pdf_title") or title),
        "PDF_AUTHOR": escape_latex(author),
        "HEADER_LEFT": escape_latex(data.get("header_left") or title),
        "HEADER_RIGHT": escape_latex(data.get("header_right") or date_str),
        "TITLE": escape_latex(title),
        "SUBTITLE_BLOCK": subtitle_block,
        "AUTHOR": escape_latex(author or "Author"),
        "DATE": escape_latex(date_str),
        "ABSTRACT_BLOCK": abstract_block,
        "TOC_BLOCK": toc_block,
        "SECTIONS_BLOCK": sections_block,
    }


def _render_project_brief_blocks(data: dict[str, Any]) -> dict[str, str]:
    full_name = str(data.get("full_name") or data.get("name") or "").strip()
    target_role = str(data.get("role") or "").strip()
    target_company = str(data.get("company") or "").strip()
    default_sub = "Selected Engineering Case Studies"
    if target_role and target_company:
        default_sub = f"Selected Work Samples for {target_role} at {target_company}"
    elif target_role:
        default_sub = f"Selected Work Samples for {target_role}"
    subtitle = str(data.get("subtitle") or default_sub).strip()

    contact_items = _build_contact_items(data)
    contact_line = r" \textbar\ ".join(rf"\mbox{{{item}}}" for item in contact_items)

    intro = str(data.get("intro") or data.get("summary") or "").strip()
    intro_block = (
        "\\section*{Overview}\n{\\small " + escape_latex(intro, preserve_newlines=True) + "}\n"
        if intro
        else ""
    )

    studies = data.get("case_studies") or data.get("projects") or []
    chunks: list[str] = []
    for cs in studies:
        if not isinstance(cs, dict):
            continue
        title = str(cs.get("name") or cs.get("title") or "Project").strip()
        url = str(cs.get("url") or "").strip()
        dates = str(cs.get("dates") or cs.get("date") or "").strip()
        stack = cs.get("tech") or cs.get("stack") or ""
        if isinstance(stack, list):
            stack = ", ".join(str(x).strip() for x in stack if str(x).strip())
        sec_hdr = escape_latex(title) + (f" ({escape_latex(dates)})" if dates else "")
        lines = [rf"\section*{{{sec_hdr}}}"]
        meta_parts: list[str] = []
        if stack:
            meta_parts.append(rf"\textbf{{Stack:}} {escape_latex(stack)}")
        if url:
            meta_parts.append(rf"\textbf{{Link:}} {_format_link(_short_url_label(url), url)}")
        if meta_parts:
            lines.append(r"{\small " + r" \\ ".join(meta_parts) + r"}\par")
        for field_key, field_lbl in (
            ("problem", "Problem"),
            ("architecture", "Approach & Architecture"),
            ("tradeoffs", "Key Tradeoffs"),
            ("outcome", "Verified Outcome"),
        ):
            val = str(cs.get(field_key) or "").strip()
            if val:
                lines.append(rf"{{\small \textbf{{{escape_latex(field_lbl)}:}} {escape_latex(val, preserve_newlines=True)}}}\par")
        bullets = cs.get("bullets") or cs.get("highlights") or []
        if isinstance(bullets, list) and bullets:
            lines.append(r"\begin{itemize}[leftmargin=1.2em, itemsep=1.5pt, parsep=0pt, topsep=2pt]")
            for b in bullets:
                if str(b or "").strip():
                    lines.append(rf"  \briefitem{{{escape_latex(b)}}}")
            lines.append(r"\end{itemize}")
        chunks.append("\n".join(lines))

    return {
        "PAPER_SIZE": _validated_paper_size(data.get("paper"), "letterpaper"),
        "FONT_SIZE": _validated_font_size(data.get("font_size"), "10pt"),
        "MARGIN": _validated_margin(data.get("margin"), "0.6in"),
        "ACCENT_RGB": _validated_rgb(data.get("accent_rgb"), "24,64,120"),
        "PDF_TITLE": escape_latex(data.get("pdf_title") or (f"{full_name} - Work Samples" if full_name else "Work Samples")),
        "PDF_AUTHOR": escape_latex(full_name),
        "FULL_NAME": escape_latex(full_name),
        "BRIEF_SUBTITLE": escape_latex(subtitle),
        "CONTACT_LINE": contact_line,
        "INTRO_BLOCK": intro_block,
        "CASE_STUDIES_BLOCK": "\n\n".join(chunks) + ("\n" if chunks else ""),
    }


def _render_references_blocks(data: dict[str, Any]) -> dict[str, str]:
    full_name = str(data.get("full_name") or data.get("name") or "").strip()
    role = str(data.get("role") or "").strip()
    company = str(data.get("company") or "").strip()
    role_suffix = ""
    if role and company:
        role_suffix = f" -- {escape_latex(role)} at {escape_latex(company)}"
    elif role:
        role_suffix = f" -- {escape_latex(role)}"
    contact_items = _build_contact_items(data)
    contact_line = r" \textbar\ ".join(rf"\mbox{{{item}}}" for item in contact_items)

    refs = data.get("references") or []
    chunks: list[str] = []
    for ref in refs:
        if not isinstance(ref, dict) or not ref.get("name"):
            continue
        rname = escape_latex(ref["name"])
        rtitle = escape_latex(ref.get("title") or "")
        rorg = escape_latex(ref.get("company") or ref.get("organization") or "")
        rrel = escape_latex(ref.get("relationship") or "")
        remail = str(ref.get("email") or "").strip()
        rphone = str(ref.get("phone") or "").strip()
        rnote = str(ref.get("notes") or "").strip()
        lines = [rf"\textbf{{{rname}}}"]
        if rtitle or rorg:
            lines.append(" \\\\\n" + ", ".join(x for x in (rtitle, rorg) if x))
        if rrel:
            lines.append(rf" \\ \textit{{\small Relationship: {rrel}}}")
        contact_bits = []
        if remail:
            contact_bits.append(rf"\href{{mailto:{escape_url(remail)}}}{{{escape_latex(remail)}}}")
        if rphone:
            contact_bits.append(escape_latex(rphone))
        if contact_bits:
            lines.append(r" \\ {\small " + r" \textbar\ ".join(contact_bits) + "}")
        if rnote:
            lines.append(rf" \\ {{\small {escape_latex(rnote)}}}")
        chunks.append("".join(lines) + "\n\\vspace{6pt}")

    if not chunks:
        chunks.append(r"{\small Verified professional references available upon request.}")

    return {
        "PAPER_SIZE": _validated_paper_size(data.get("paper"), "letterpaper"),
        "FONT_SIZE": _validated_font_size(data.get("font_size"), "10pt"),
        "MARGIN": _validated_margin(data.get("margin"), "0.7in"),
        "ACCENT_RGB": _validated_rgb(data.get("accent_rgb"), "24,64,120"),
        "PDF_TITLE": escape_latex(data.get("pdf_title") or (f"{full_name} - References" if full_name else "References")),
        "PDF_AUTHOR": escape_latex(full_name),
        "FULL_NAME": escape_latex(full_name),
        "ROLE_SUFFIX": role_suffix,
        "CONTACT_LINE": contact_line,
        "REFERENCES_BLOCK": "\n\n".join(chunks) + "\n",
    }


def render_template(
    template_path: Path,
    data: dict[str, Any],
    allow_unresolved: bool = False,
) -> tuple[str, list[str]]:
    """Render an Overleaf .tex template from JSON data with full LaTeX escaping."""
    raw_tex = template_path.read_text(encoding="utf-8")
    placeholders = set(_PLACEHOLDER_RE.findall(raw_tex))

    replacements: dict[str, str] = {}
    tname = template_path.name
    if "project_brief" in tname or "CASE_STUDIES_BLOCK" in placeholders:
        replacements.update(_render_project_brief_blocks(data))
    elif "references" in tname or "REFERENCES_BLOCK" in placeholders:
        replacements.update(_render_references_blocks(data))
    else:
        if "resume" in tname or "SUMMARY_BLOCK" in placeholders or "EXPERIENCE_BLOCK" in placeholders:
            replacements.update(_render_resume_blocks(data))
        if "cover_letter" in tname or "BODY_PARAGRAPHS" in placeholders or "SALUTATION" in placeholders:
            replacements.update(_render_cover_letter_blocks(data))
        if "article_report" in tname or "SECTIONS_BLOCK" in placeholders or "ABSTRACT_BLOCK" in placeholders:
            replacements.update(_render_report_blocks(data))

    # Generic scalar/list substitution from data['vars'] and top-level keys
    extra_vars = data.get("vars") if isinstance(data.get("vars"), dict) else {}
    merged_scalars: dict[str, Any] = {}
    for k, v in data.items():
        if isinstance(v, (str, int, float, bool)):
            merged_scalars[str(k).upper()] = v
            merged_scalars[str(k)] = v
    for k, v in extra_vars.items():
        merged_scalars[str(k).upper()] = v
        merged_scalars[str(k)] = v

    for key in placeholders:
        if key in replacements:
            continue
        if key in merged_scalars:
            replacements[key] = escape_latex(merged_scalars[key], preserve_newlines=True)
        elif key.lower() in merged_scalars:
            replacements[key] = escape_latex(merged_scalars[key.lower()], preserve_newlines=True)

    rendered = _PLACEHOLDER_RE.sub(
        lambda m: replacements[m.group(1)] if m.group(1) in replacements else m.group(0),
        raw_tex,
    )
    remaining = sorted(set(_PLACEHOLDER_RE.findall(rendered)))
    if remaining and not allow_unresolved:
        raise ValueError(f"Unresolved template placeholders: {remaining}")
    return rendered, remaining


# ---------------------------------------------------------------------------
# Compilation helpers
# ---------------------------------------------------------------------------


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> list[Path]:
    dest_root = dest_dir.resolve()
    extracted: list[Path] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise ValueError(f"Refusing symlink entry in zip archive: {info.filename}")
            rel = Path(info.filename)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Unsafe zip path traversal entry: {info.filename}")
            target = (dest_root / rel).resolve()
            if target != dest_root and dest_root not in target.parents:
                raise ValueError(f"Zip entry escapes target directory: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_f, open(target, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
                extracted.append(target)
    return extracted


def _detect_main_tex(project_dir: Path, requested_main: str | None = None) -> Path:
    if requested_main:
        cand = (project_dir / requested_main).resolve()
        if not cand.exists() or not cand.is_file():
            raise FileNotFoundError(f"Specified main .tex not found in project: {requested_main}")
        return cand
    root_main = project_dir / "main.tex"
    if root_main.is_file():
        return root_main
    tex_files = sorted(p for p in project_dir.rglob("*.tex") if p.is_file())
    if not tex_files:
        raise FileNotFoundError(f"No .tex files found in {project_dir}")
    doc_candidates = []
    for p in tex_files:
        try:
            content = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if re.search(r"^\s*\\documentclass\b", content, re.MULTILINE):
            doc_candidates.append(p)
    if len(doc_candidates) == 1:
        return doc_candidates[0]
    root_tex = [p for p in tex_files if p.parent == project_dir]
    if len(root_tex) == 1:
        return root_tex[0]
    if len(tex_files) == 1:
        return tex_files[0]
    rels = [str(p.relative_to(project_dir)) for p in (doc_candidates or tex_files)]
    raise ValueError(f"Ambiguous main .tex file; pass --main. Candidates: {rels}")


def _extract_latex_error_lines(log_path: Path, max_lines: int = 40) -> str:
    if not log_path.exists():
        return ""
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    for i, line in enumerate(lines):
        if line.startswith("!"):
            start = max(0, i - 4)
            end = min(len(lines), i + max_lines - 4)
            return "\n".join(lines[start:end])
    return "\n".join(lines[-max_lines:])


def _pdfinfo_dict(pdf_path: Path, backend: str = "auto") -> dict[str, Any]:
    pdfinfo_bin = shutil.which("pdfinfo")
    if pdfinfo_bin and backend != "pypdf":
        proc = _run_cmd([pdfinfo_bin, str(pdf_path)])
        if proc.returncode == 0:
            meta: dict[str, str] = {}
            for line in proc.stdout.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            pages = int(meta.get("Pages", "0"))
            return {
                "path": str(pdf_path),
                "pages": pages,
                "page_size": meta.get("Page size", ""),
                "page_rot": meta.get("Page rot", "0"),
                "encrypted": meta.get("Encrypted", "no").lower() != "no",
                "file_size": pdf_path.stat().st_size,
                "pdf_version": meta.get("PDF version", ""),
                "metadata": {
                    "title": meta.get("Title", ""),
                    "author": meta.get("Author", ""),
                    "subject": meta.get("Subject", ""),
                    "creator": meta.get("Creator", ""),
                    "producer": meta.get("Producer", ""),
                },
                "backend": "pdfinfo",
            }
    if HAS_PYPDF:
        reader = PdfReader(str(pdf_path))
        box = reader.pages[0].mediabox if len(reader.pages) > 0 else None
        raw_meta = reader.metadata or {}
        return {
            "path": str(pdf_path),
            "pages": len(reader.pages),
            "page_size": f"{float(box.width):.2f} x {float(box.height):.2f} pts" if box else "",
            "page_rot": str(reader.pages[0].get("/Rotate", 0)) if len(reader.pages) > 0 else "0",
            "encrypted": bool(reader.is_encrypted),
            "file_size": pdf_path.stat().st_size,
            "pdf_version": reader.pdf_header,
            "metadata": {
                "title": str(raw_meta.get("/Title", "") or ""),
                "author": str(raw_meta.get("/Author", "") or ""),
                "subject": str(raw_meta.get("/Subject", "") or ""),
                "creator": str(raw_meta.get("/Creator", "") or ""),
                "producer": str(raw_meta.get("/Producer", "") or ""),
            },
            "backend": "pypdf",
        }
    raise RuntimeError("Neither pdfinfo nor pypdf is available to inspect PDF metadata.")


def _render_pdf_pages(
    pdf_path: Path,
    out_dir: Path,
    prefix: str = "page",
    dpi: int = 150,
    first_page: int | None = None,
    last_page: int | None = None,
    chmod_mode: int | None = None,
) -> list[str]:
    pdftoppm_bin = shutil.which("pdftoppm")
    if not pdftoppm_bin:
        raise RuntimeError("pdftoppm is not installed.")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_prefix = out_dir / prefix
    cmd = [pdftoppm_bin, "-png", "-r", str(dpi)]
    if first_page is not None:
        cmd.extend(["-f", str(first_page)])
    if last_page is not None:
        cmd.extend(["-l", str(last_page)])
    cmd.extend([str(pdf_path), str(out_prefix)])
    proc = _run_cmd(cmd)
    if proc.returncode != 0:
        raise RuntimeError(f"pdftoppm failed: {proc.stderr.strip() or proc.stdout.strip()}")
    generated = sorted(out_dir.glob(f"{prefix}-*.png"))
    for p in generated:
        _apply_chmod(p, chmod_mode)
    return [str(p) for p in generated]


def compile_latex(
    input_path: Path,
    out_pdf: Path | None = None,
    main_tex_rel: str | None = None,
    engine: str = "pdflatex",
    passes: int = 2,
    keep_aux: bool = False,
    png_dir: Path | None = None,
    dpi: int = 150,
    chmod_mode: int | None = None,
) -> dict[str, Any]:
    """Compile a standalone .tex, Overleaf directory, or Overleaf .zip archive."""
    if engine not in ("pdflatex", "lualatex", "xelatex"):
        raise ValueError(f"Unsupported engine {engine!r}; choose pdflatex, lualatex, or xelatex.")
    engine_bin = shutil.which(engine)
    if not engine_bin:
        available = [e for e in ("pdflatex", "lualatex", "xelatex") if shutil.which(e)]
        raise RuntimeError(f"LaTeX engine {engine!r} is not installed on this host. Available engines: {available}")
    if passes < 1:
        raise ValueError("--passes must be >= 1.")
    if not input_path.exists():
        raise FileNotFoundError(f"Input not found: {input_path}")

    with tempfile.TemporaryDirectory(prefix="overleaf_compile_") as tmp_str:
        tmp_dir = Path(tmp_str)
        work_dir = tmp_dir / "work"
        work_dir.mkdir(parents=True, exist_ok=True)

        if input_path.is_file() and input_path.suffix.lower() == ".zip":
            _safe_extract_zip(input_path, work_dir)
            main_tex = _detect_main_tex(work_dir, main_tex_rel)
            default_out = input_path.with_suffix(".pdf")
            aux_dest_dir = input_path.parent
        elif input_path.is_dir():
            shutil.copytree(input_path, work_dir, dirs_exist_ok=True)
            main_tex = _detect_main_tex(work_dir, main_tex_rel)
            default_out = input_path / f"{main_tex.stem}.pdf"
            aux_dest_dir = input_path
        elif input_path.is_file() and input_path.suffix.lower() == ".tex":
            # Compile inside work_dir while setting TEXINPUTS to input_path.parent so relative assets resolve without cluttering source dir
            shutil.copy2(input_path, work_dir / input_path.name)
            main_tex = work_dir / input_path.name
            default_out = input_path.with_suffix(".pdf")
            aux_dest_dir = input_path.parent
        else:
            raise ValueError(f"Input must be a .tex file, directory, or .zip archive: {input_path}")

        target_pdf = (out_pdf or default_out).resolve()
        tex_dir = main_tex.parent
        env = os.environ.copy()
        if input_path.is_file() and input_path.suffix.lower() == ".tex":
            existing_ti = env.get("TEXINPUTS", "")
            env["TEXINPUTS"] = f"{tex_dir}:{input_path.parent.resolve()}:{existing_ti}"

        ran_bibtex = False
        total_passes = passes
        for idx in range(1, total_passes + 1):
            proc = _run_cmd(
                [engine_bin, "-interaction=nonstopmode", "-halt-on-error", main_tex.name],
                cwd=tex_dir,
                env=env,
                timeout=180,
            )
            log_file = main_tex.with_suffix(".log")
            if proc.returncode != 0:
                excerpt = _extract_latex_error_lines(log_file)
                raise RuntimeError(
                    f"{engine} failed on pass {idx}/{total_passes} for {main_tex.name}:\n{excerpt or proc.stdout[-1500:]}"
                )
            aux_file = main_tex.with_suffix(".aux")
            if idx == 1 and not ran_bibtex and aux_file.exists():
                aux_txt = aux_file.read_text(encoding="utf-8", errors="ignore")
                if r"\citation{" in aux_txt and list(tex_dir.glob("*.bib")) and shutil.which("bibtex"):
                    bib_proc = _run_cmd(["bibtex", main_tex.stem], cwd=tex_dir, env=env, timeout=60)
                    if bib_proc.returncode != 0:
                        raise RuntimeError(f"bibtex failed:\n{bib_proc.stdout}\n{bib_proc.stderr}")
                    ran_bibtex = True
                    if total_passes < 3:
                        total_passes = 3
                        # Run pass 2 and 3 after bibtex
                        for extra_idx in range(2, 4):
                            p_extra = _run_cmd(
                                [engine_bin, "-interaction=nonstopmode", "-halt-on-error", main_tex.name],
                                cwd=tex_dir,
                                env=env,
                                timeout=180,
                            )
                            if p_extra.returncode != 0:
                                excerpt = _extract_latex_error_lines(log_file)
                                raise RuntimeError(f"{engine} failed on pass {extra_idx}: {excerpt}")
                        break

        built_pdf = main_tex.with_suffix(".pdf")
        if not built_pdf.exists():
            raise RuntimeError(f"{engine} finished without producing {built_pdf.name}.")

        _atomic_copy_file(built_pdf, target_pdf, chmod_mode=chmod_mode)

        if keep_aux:
            aux_dest_dir.mkdir(parents=True, exist_ok=True)
            for ext in (".aux", ".log", ".out", ".toc", ".bbl", ".blg"):
                cand = main_tex.with_suffix(ext)
                if cand.exists():
                    _atomic_copy_file(cand, aux_dest_dir / cand.name, chmod_mode=chmod_mode)

        info = _pdfinfo_dict(target_pdf)
        png_pages: list[str] = []
        if png_dir is not None:
            png_pages = _render_pdf_pages(
                target_pdf,
                png_dir.resolve(),
                prefix=target_pdf.stem,
                dpi=dpi,
                chmod_mode=chmod_mode,
            )

        log_warnings: list[str] = []
        log_file = main_tex.with_suffix(".log")
        if log_file.exists():
            for line in log_file.read_text(encoding="utf-8", errors="replace").splitlines():
                if "Overfull \\hbox" in line or "LaTeX Warning:" in line:
                    log_warnings.append(line.strip())

        return {
            "status": "ok",
            "engine": engine,
            "passes": total_passes,
            "bibtex_ran": ran_bibtex,
            "main_tex": main_tex.name,
            "output_pdf": str(target_pdf),
            "pages": info["pages"],
            "page_size": info["page_size"],
            "file_size": info["file_size"],
            "png_pages": png_pages,
            "warnings": log_warnings[:20],
        }


# ---------------------------------------------------------------------------
# PDF editing / management implementations
# ---------------------------------------------------------------------------


def extract_text_pdf(
    pdf_path: Path,
    pages_spec: str | None = None,
    layout: bool = True,
    backend: str = "auto",
) -> dict[str, Any]:
    chosen = _choose_backend(backend, "extract-text")
    info = _pdfinfo_dict(pdf_path, backend=chosen if chosen == "pypdf" else "auto")
    total_pages = info["pages"]
    selected_pages = parse_page_spec(pages_spec, total_pages) if pages_spec else list(range(1, total_pages + 1))

    if chosen == "pypdf":
        reader = PdfReader(str(pdf_path))
        chunks = [reader.pages[p - 1].extract_text() or "" for p in selected_pages]
        full_text = "\n\n".join(chunks).strip()
        used_backend = "pypdf"
    else:
        pdftotext_bin = shutil.which("pdftotext")
        if not pdftotext_bin:
            raise RuntimeError("Neither pypdf nor pdftotext is available.")
        chunks = []
        for p in selected_pages:
            cmd = [pdftotext_bin]
            if layout:
                cmd.append("-layout")
            cmd.extend(["-f", str(p), "-l", str(p), str(pdf_path), "-"])
            proc = _run_cmd(cmd)
            if proc.returncode != 0:
                raise RuntimeError(f"pdftotext failed on page {p}: {proc.stderr.strip()}")
            chunks.append(proc.stdout.strip())
        full_text = "\n\n".join(chunks).strip()
        used_backend = "pdftotext"

    stats = _word_and_char_stats(full_text)
    return {
        "status": "ok",
        "path": str(pdf_path),
        "selected_pages": selected_pages,
        "total_pages": total_pages,
        "backend": used_backend,
        **stats,
        "text": full_text,
    }


def merge_pdfs(
    inputs: list[Path],
    out_pdf: Path,
    backend: str = "auto",
    chmod_mode: int | None = None,
) -> dict[str, Any]:
    if len(inputs) < 2:
        raise ValueError("merge requires at least 2 input PDF files.")
    for p in inputs:
        if not p.exists():
            raise FileNotFoundError(f"Input PDF not found: {p}")

    _ensure_parent(out_pdf)
    chosen = _choose_backend(backend, "merge")
    if chosen == "pypdf":
        writer = PdfWriter()
        for p in inputs:
            writer.append(str(p))
        with tempfile.NamedTemporaryFile(prefix=".merge_", suffix=".pdf", dir=str(out_pdf.parent), delete=False) as tf:
            tmp_out = Path(tf.name)
        try:
            with open(tmp_out, "wb") as fh:
                writer.write(fh)
            _apply_chmod(tmp_out, chmod_mode)
            os.replace(tmp_out, out_pdf)
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise
        used_backend = "pypdf"
    else:
        with tempfile.TemporaryDirectory(prefix="merge_cli_") as td:
            tmp_out = Path(td) / "merged.pdf"
            pdfunite_bin = shutil.which("pdfunite")
            gs_bin = shutil.which("gs")
            if pdfunite_bin:
                proc = _run_cmd([pdfunite_bin, *[str(p) for p in inputs], str(tmp_out)])
                if proc.returncode != 0:
                    raise RuntimeError(f"pdfunite failed: {proc.stderr.strip()}")
                used_backend = "pdfunite"
            elif gs_bin:
                proc = _run_cmd(
                    [gs_bin, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=pdfwrite", f"-sOutputFile={tmp_out}", *[str(p) for p in inputs]]
                )
                if proc.returncode != 0:
                    raise RuntimeError(f"gs merge failed: {proc.stderr.strip()}")
                used_backend = "gs"
            else:
                raise RuntimeError("No merge backend available (need pypdf, pdfunite, or gs).")
            _atomic_copy_file(tmp_out, out_pdf, chmod_mode=chmod_mode)

    info = _pdfinfo_dict(out_pdf)
    return {
        "status": "ok",
        "inputs": [str(p) for p in inputs],
        "output_pdf": str(out_pdf),
        "pages": info["pages"],
        "file_size": info["file_size"],
        "backend": used_backend,
    }


def split_pdf(
    input_pdf: Path,
    pages_spec: str | None = None,
    out_pdf: Path | None = None,
    every_page: bool = False,
    out_dir: Path | None = None,
    prefix: str = "page",
    backend: str = "auto",
    chmod_mode: int | None = None,
) -> dict[str, Any]:
    if not input_pdf.exists():
        raise FileNotFoundError(f"Input PDF not found: {input_pdf}")
    chosen = _choose_backend(backend, "split")
    info = _pdfinfo_dict(input_pdf, backend=chosen if chosen == "pypdf" else "auto")
    total_pages = info["pages"]

    if every_page:
        target_dir = (out_dir or input_pdf.parent).resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        page_nums = parse_page_spec(pages_spec, total_pages) if pages_spec else list(range(1, total_pages + 1))
        outputs: list[str] = []
        if chosen == "pypdf":
            reader = PdfReader(str(input_pdf))
            for p in page_nums:
                writer = PdfWriter()
                writer.add_page(reader.pages[p - 1])
                dest = target_dir / f"{prefix}_{p:03d}.pdf"
                with tempfile.NamedTemporaryFile(prefix=".split_", suffix=".pdf", dir=str(target_dir), delete=False) as tf:
                    tmp_out = Path(tf.name)
                try:
                    with open(tmp_out, "wb") as fh:
                        writer.write(fh)
                    _apply_chmod(tmp_out, chmod_mode)
                    os.replace(tmp_out, dest)
                except Exception:
                    tmp_out.unlink(missing_ok=True)
                    raise
                outputs.append(str(dest))
            used_backend = "pypdf"
        else:
            gs_bin = shutil.which("gs")
            if not gs_bin:
                raise RuntimeError("gs is required for CLI split fallback.")
            for p in page_nums:
                dest = target_dir / f"{prefix}_{p:03d}.pdf"
                with tempfile.TemporaryDirectory(prefix="split_cli_") as td:
                    tmp_out = Path(td) / "out.pdf"
                    proc = _run_cmd(
                        [gs_bin, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=pdfwrite", f"-sPageList={p}", f"-sOutputFile={tmp_out}", str(input_pdf)]
                    )
                    if proc.returncode != 0:
                        raise RuntimeError(f"gs split failed on page {p}: {proc.stderr.strip()}")
                    _atomic_copy_file(tmp_out, dest, chmod_mode=chmod_mode)
                outputs.append(str(dest))
            used_backend = "gs"
        return {
            "status": "ok",
            "input_pdf": str(input_pdf),
            "mode": "every_page",
            "selected_pages": page_nums,
            "outputs": outputs,
            "backend": used_backend,
        }

    if not pages_spec or not out_pdf:
        raise ValueError("Provide --pages and --out (or use --every-page with --out-dir).")
    page_nums = parse_page_spec(pages_spec, total_pages)
    _ensure_parent(out_pdf)
    if chosen == "pypdf":
        reader = PdfReader(str(input_pdf))
        writer = PdfWriter()
        for p in page_nums:
            writer.add_page(reader.pages[p - 1])
        with tempfile.NamedTemporaryFile(prefix=".split_", suffix=".pdf", dir=str(out_pdf.parent), delete=False) as tf:
            tmp_out = Path(tf.name)
        try:
            with open(tmp_out, "wb") as fh:
                writer.write(fh)
            _apply_chmod(tmp_out, chmod_mode)
            os.replace(tmp_out, out_pdf)
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise
        used_backend = "pypdf"
    else:
        gs_bin = shutil.which("gs")
        if not gs_bin:
            raise RuntimeError("gs is required for CLI split fallback.")
        with tempfile.TemporaryDirectory(prefix="split_cli_") as td:
            tmp_out = Path(td) / "out.pdf"
            page_list_str = ",".join(str(p) for p in page_nums)
            proc = _run_cmd(
                [gs_bin, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=pdfwrite", f"-sPageList={page_list_str}", f"-sOutputFile={tmp_out}", str(input_pdf)]
            )
            if proc.returncode != 0:
                raise RuntimeError(f"gs split failed: {proc.stderr.strip()}")
            _atomic_copy_file(tmp_out, out_pdf, chmod_mode=chmod_mode)
        used_backend = "gs"

    out_info = _pdfinfo_dict(out_pdf)
    return {
        "status": "ok",
        "input_pdf": str(input_pdf),
        "output_pdf": str(out_pdf),
        "selected_pages": page_nums,
        "pages": out_info["pages"],
        "file_size": out_info["file_size"],
        "backend": used_backend,
    }


def rotate_pdf(
    input_pdf: Path,
    angle: int,
    out_pdf: Path,
    pages_spec: str | None = None,
    backend: str = "auto",
    chmod_mode: int | None = None,
) -> dict[str, Any]:
    if angle % 90 != 0:
        raise ValueError(f"Rotation angle must be a multiple of 90 (got {angle}).")
    norm_angle = angle % 360
    chosen = _choose_backend(backend, "rotate")
    info = _pdfinfo_dict(input_pdf, backend=chosen if chosen == "pypdf" else "auto")
    total_pages = info["pages"]
    target_pages = set(parse_page_spec(pages_spec, total_pages)) if pages_spec else set(range(1, total_pages + 1))

    _ensure_parent(out_pdf)
    if chosen == "pypdf":
        reader = PdfReader(str(input_pdf))
        writer = PdfWriter()
        for idx, page in enumerate(reader.pages, start=1):
            if idx in target_pages and norm_angle != 0:
                page.rotate(norm_angle)
            writer.add_page(page)
        with tempfile.NamedTemporaryFile(prefix=".rot_", suffix=".pdf", dir=str(out_pdf.parent), delete=False) as tf:
            tmp_out = Path(tf.name)
        try:
            with open(tmp_out, "wb") as fh:
                writer.write(fh)
            _apply_chmod(tmp_out, chmod_mode)
            os.replace(tmp_out, out_pdf)
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise
        used_backend = "pypdf"
    else:
        gs_bin = shutil.which("gs")
        if not gs_bin:
            raise RuntimeError("gs is required for CLI rotate fallback.")
        with tempfile.TemporaryDirectory(prefix="rot_cli_") as td:
            td_path = Path(td)
            ps_path = td_path / "rot.ps"
            tmp_out = td_path / "out.pdf"
            targets_ps = " ".join(f"{p} true" for p in sorted(target_pages))
            ps_path.write_text(
                f"""/TargetPages << {targets_ps} >> def
<<
  /EndPage {{
    2 eq {{ pop false }} {{
      1 add TargetPages exch known {{
        [ /Rotate {norm_angle} /PAGE pdfmark
      }} if
      true
    }} ifelse
  }} bind
>> setpagedevice
""",
                encoding="utf-8",
            )
            proc = _run_cmd(
                [gs_bin, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=pdfwrite", "-dAutoRotatePages=/None", f"-sOutputFile={tmp_out}", str(ps_path), str(input_pdf)]
            )
            if proc.returncode != 0:
                raise RuntimeError(f"gs rotate failed: {proc.stderr.strip()}")
            _atomic_copy_file(tmp_out, out_pdf, chmod_mode=chmod_mode)
        used_backend = "gs"

    return {
        "status": "ok",
        "input_pdf": str(input_pdf),
        "output_pdf": str(out_pdf),
        "angle": norm_angle,
        "rotated_pages": sorted(target_pages),
        "backend": used_backend,
    }


def _ps_escape_string(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def watermark_pdf(
    input_pdf: Path,
    out_pdf: Path,
    text: str | None = None,
    watermark_pdf_path: Path | None = None,
    pages_spec: str | None = None,
    angle: float = 45.0,
    font_size: int = 44,
    gray: float = 0.82,
    position: str = "diagonal",
    backend: str = "auto",
    chmod_mode: int | None = None,
) -> dict[str, Any]:
    if not text and not watermark_pdf_path:
        raise ValueError("Provide either --text or --watermark-pdf.")
    if watermark_pdf_path and not watermark_pdf_path.exists():
        raise FileNotFoundError(f"Watermark PDF not found: {watermark_pdf_path}")

    chosen = _choose_backend(backend, "watermark")
    info = _pdfinfo_dict(input_pdf, backend=chosen if chosen == "pypdf" else "auto")
    total_pages = info["pages"]
    target_pages = set(parse_page_spec(pages_spec, total_pages)) if pages_spec else set(range(1, total_pages + 1))

    _ensure_parent(out_pdf)
    gs_bin = shutil.which("gs")

    if chosen == "pypdf":
        writer = PdfWriter(clone_from=str(input_pdf))
        overlay_reader: Any = None
        if watermark_pdf_path:
            overlay_reader = PdfReader(str(watermark_pdf_path))
            if len(overlay_reader.pages) < 1:
                raise ValueError("Watermark PDF has zero pages.")

        with tempfile.TemporaryDirectory(prefix="wm_stamp_") as td:
            td_path = Path(td)
            text_stamp_cache: dict[tuple[int, int], Any] = {}
            for idx, page in enumerate(writer.pages, start=1):
                if idx in target_pages:
                    if overlay_reader is not None:
                        wm_page = overlay_reader.pages[min(idx - 1, len(overlay_reader.pages) - 1)]
                        page.merge_page(wm_page, over=True)
                    else:
                        if not gs_bin:
                            raise RuntimeError("Ghostscript (gs) is needed to render text watermark stamps.")
                        w = int(round(float(page.mediabox.width)))
                        h = int(round(float(page.mediabox.height)))
                        if (w, h) not in text_stamp_cache:
                            stamp_ps = td_path / f"stamp_{w}_{h}.ps"
                            stamp_pdf = td_path / f"stamp_{w}_{h}.pdf"
                            escaped = _ps_escape_string(text or "")
                            if position == "footer":
                                draw_cmd = (
                                    f"/Helvetica-Bold findfont {max(10, min(font_size, 18))} scalefont setfont\n"
                                    f"{gray:.2f} setgray\n"
                                    f"{w / 2:.2f} 22 moveto ({escaped}) dup stringwidth pop -2 div 0 rmoveto show\n"
                                )
                            else:
                                draw_cmd = (
                                    f"/Helvetica-Bold findfont {font_size} scalefont setfont\n"
                                    f"{gray:.2f} setgray\n"
                                    f"{w / 2:.2f} {h / 2:.2f} translate {angle:.1f} rotate\n"
                                    f"({escaped}) dup stringwidth pop -2 div {-font_size / 3:.2f} moveto show\n"
                                )
                            stamp_ps.write_text(
                                f"<< /PageSize [{w} {h}] >> setpagedevice\ngsave\n{draw_cmd}grestore\nshowpage\n",
                                encoding="utf-8",
                            )
                            proc = _run_cmd(
                                [gs_bin, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=pdfwrite", f"-sOutputFile={stamp_pdf}", str(stamp_ps)]
                            )
                            if proc.returncode != 0:
                                raise RuntimeError(f"gs watermark stamp failed: {proc.stderr.strip()}")
                            text_stamp_cache[(w, h)] = PdfReader(str(stamp_pdf)).pages[0]
                        page.merge_page(text_stamp_cache[(w, h)], over=False)

        with tempfile.NamedTemporaryFile(prefix=".wm_", suffix=".pdf", dir=str(out_pdf.parent), delete=False) as tf:
            tmp_out = Path(tf.name)
        try:
            with open(tmp_out, "wb") as fh:
                writer.write(fh)
            _apply_chmod(tmp_out, chmod_mode)
            os.replace(tmp_out, out_pdf)
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise
        used_backend = "pypdf"
    else:
        if not gs_bin:
            raise RuntimeError("gs is required for CLI watermark fallback.")
        if watermark_pdf_path and not text:
            raise RuntimeError("CLI fallback without pypdf only supports --text watermarks (install pypdf for PDF-on-PDF overlay).")
        with tempfile.TemporaryDirectory(prefix="wm_cli_") as td:
            td_path = Path(td)
            ps_path = td_path / "wm.ps"
            tmp_out = td_path / "out.pdf"
            escaped = _ps_escape_string(text or "")
            targets_ps = " ".join(f"{p} true" for p in sorted(target_pages))
            if position == "footer":
                body = (
                    f"/Helvetica-Bold findfont {max(10, min(font_size, 18))} scalefont setfont\n"
                    f"{gray:.2f} setgray\n"
                    "currentpagedevice /PageSize get aload pop pop 2 div 22 moveto\n"
                    f"({escaped}) dup stringwidth pop -2 div 0 rmoveto show\n"
                )
            else:
                body = (
                    f"/Helvetica-Bold findfont {font_size} scalefont setfont\n"
                    f"{gray:.2f} setgray\n"
                    "currentpagedevice /PageSize get aload pop 2 div exch 2 div exch translate\n"
                    f"{angle:.1f} rotate\n"
                    f"({escaped}) dup stringwidth pop -2 div {-font_size / 3:.2f} moveto show\n"
                )
            ps_path.write_text(
                f"""/TargetPages << {targets_ps} >> def
<<
  /EndPage {{
    2 eq {{ pop false }} {{
      1 add TargetPages exch known {{
        gsave
{body}
        grestore
      }} if
      true
    }} ifelse
  }} bind
>> setpagedevice
""",
                encoding="utf-8",
            )
            proc = _run_cmd(
                [gs_bin, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=pdfwrite", f"-sOutputFile={tmp_out}", str(ps_path), str(input_pdf)]
            )
            if proc.returncode != 0:
                raise RuntimeError(f"gs watermark failed: {proc.stderr.strip()}")
            _atomic_copy_file(tmp_out, out_pdf, chmod_mode=chmod_mode)
        used_backend = "gs"

    return {
        "status": "ok",
        "input_pdf": str(input_pdf),
        "output_pdf": str(out_pdf),
        "watermarked_pages": sorted(target_pages),
        "backend": used_backend,
    }


def compress_pdf(
    input_pdf: Path,
    out_pdf: Path,
    preset: str = "ebook",
    backend: str = "auto",
    chmod_mode: int | None = None,
) -> dict[str, Any]:
    if not input_pdf.exists():
        raise FileNotFoundError(f"Input PDF not found: {input_pdf}")
    if preset not in ("screen", "ebook", "printer", "prepress", "default"):
        raise ValueError(f"Invalid compression preset: {preset!r}")

    in_bytes = input_pdf.stat().st_size
    chosen = _choose_backend(backend, "compress")
    _ensure_parent(out_pdf)

    gs_bin = shutil.which("gs")
    if chosen == "cli" and gs_bin:
        with tempfile.TemporaryDirectory(prefix="gs_compress_") as td:
            tmp_out = Path(td) / "compressed.pdf"
            proc = _run_cmd(
                [
                    gs_bin,
                    "-q",
                    "-sDEVICE=pdfwrite",
                    "-dCompatibilityLevel=1.4",
                    f"-dPDFSETTINGS=/{preset}",
                    "-dNOPAUSE",
                    "-dQUIET",
                    "-dBATCH",
                    f"-sOutputFile={tmp_out}",
                    str(input_pdf),
                ]
            )
            if proc.returncode != 0:
                raise RuntimeError(f"gs compress failed: {proc.stderr.strip()}")
            _atomic_copy_file(tmp_out, out_pdf, chmod_mode=chmod_mode)
        used_backend = "gs"
    elif HAS_PYPDF:
        reader = PdfReader(str(input_pdf))
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        for page in writer.pages:
            page.compress_content_streams()
        writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)
        with tempfile.NamedTemporaryFile(prefix=".cmp_", suffix=".pdf", dir=str(out_pdf.parent), delete=False) as tf:
            tmp_out = Path(tf.name)
        try:
            with open(tmp_out, "wb") as fh:
                writer.write(fh)
            _apply_chmod(tmp_out, chmod_mode)
            os.replace(tmp_out, out_pdf)
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise
        used_backend = "pypdf"
    else:
        raise RuntimeError("Neither gs nor pypdf is available for PDF compression.")

    out_bytes = out_pdf.stat().st_size
    saved = in_bytes - out_bytes
    pct = (saved / in_bytes * 100.0) if in_bytes else 0.0
    return {
        "status": "ok",
        "input_pdf": str(input_pdf),
        "output_pdf": str(out_pdf),
        "preset": preset,
        "input_bytes": in_bytes,
        "output_bytes": out_bytes,
        "saved_bytes": saved,
        "reduction_pct": round(pct, 2),
        "backend": used_backend,
    }


def convert_to_pdf(
    input_file: Path,
    out_pdf: Path | None = None,
    out_dir: Path | None = None,
    chmod_mode: int | None = None,
) -> dict[str, Any]:
    if not input_file.exists():
        raise FileNotFoundError(f"Input file not found: {input_file}")
    soffice_bin = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice_bin:
        raise RuntimeError("LibreOffice (soffice) is not installed.")

    target_pdf = (
        out_pdf.resolve()
        if out_pdf
        else ((out_dir.resolve() / f"{input_file.stem}.pdf") if out_dir else input_file.with_suffix(".pdf").resolve())
    )

    with tempfile.TemporaryDirectory(prefix="lo_convert_") as td:
        td_path = Path(td)
        lo_home = td_path / "home"
        lo_user = td_path / "lo_user"
        out_tmp = td_path / "out"
        lo_home.mkdir(parents=True, exist_ok=True)
        lo_user.mkdir(parents=True, exist_ok=True)
        out_tmp.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        env["HOME"] = str(lo_home)
        env["SAL_ENABLE_FILE_LOCKING"] = "0"

        cmd_base = [
            soffice_bin,
            "--headless",
            "--norestore",
            "--nologo",
            "--nofirststartwizard",
            f"-env:UserInstallation=file://{lo_user}",
        ]
        proc = _run_cmd(
            [*cmd_base, "--convert-to", "pdf", "--outdir", str(out_tmp), str(input_file.resolve())],
            env=env,
            timeout=120,
        )
        produced = out_tmp / f"{input_file.stem}.pdf"

        # Fallback for hosts where /etc/libreoffice/registry/main.xcd lags behind upgraded libreoffice packages
        ucf_dist = Path("/etc/libreoffice/registry/main.xcd.ucf-dist")
        share_reg = Path("/usr/lib/libreoffice/share/registry")
        if (proc.returncode != 0 or not produced.exists()) and ucf_dist.exists() and share_reg.is_dir():
            reg_dir = td_path / "reg"
            reg_dir.mkdir(parents=True, exist_ok=True)
            for item in share_reg.iterdir():
                dest = reg_dir / item.name
                if item.name == "main.xcd":
                    os.symlink(ucf_dist, dest)
                else:
                    os.symlink(item, dest)
            layers = f"xcsxcu:file://{reg_dir} res:file://{reg_dir} user:!file://{lo_user}/user/registrymodifications.xcu"
            proc = _run_cmd(
                [*cmd_base, f"-env:CONFIGURATION_LAYERS={layers}", "--convert-to", "pdf", "--outdir", str(out_tmp), str(input_file.resolve())],
                env=env,
                timeout=120,
            )

        if proc.returncode != 0 or not produced.exists():
            raise RuntimeError(
                f"soffice conversion failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
            )

        _atomic_copy_file(produced, target_pdf, chmod_mode=chmod_mode)

    info = _pdfinfo_dict(target_pdf)
    return {
        "status": "ok",
        "input_file": str(input_file),
        "output_pdf": str(target_pdf),
        "pages": info["pages"],
        "page_size": info["page_size"],
        "file_size": info["file_size"],
    }


def check_tools() -> dict[str, Any]:
    tools: dict[str, str | None] = {}
    for name in CLI_TOOLS:
        tools[name] = shutil.which(name)
    return {
        "status": "ok",
        "python": sys.executable,
        "pypdf": getattr(pypdf, "__version__", None) if HAS_PYPDF else None,
        "templates": sorted(p.name for p in TEMPLATES_DIR.glob("*.tex")) if TEMPLATES_DIR.is_dir() else [],
        "tools": tools,
    }


def check_ats_pdf(pdf_path: Path, backend: str = "auto") -> dict[str, Any]:
    """Deterministic ATS-readability & PDF hygiene verification."""
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")
    info = _pdfinfo_dict(pdf_path, backend=backend)
    pages = int(info.get("pages") or 0)
    extracted = extract_text_pdf(pdf_path, layout=True, backend=backend)
    text = extracted.get("text") or ""

    warnings: list[str] = []
    errors: list[str] = []

    if len(text.strip()) < 80:
        errors.append("NO_TEXT_LAYER: extracted text has <80 chars (possible image-only PDF).")

    ligs = re.findall(r"[\ufb00-\ufb06]", text)
    if ligs:
        warnings.append(f"LIGATURES_PRESENT: found {len(ligs)} ligature glyph(s) (fi/fl/ff); enable \\DisableLigatures.")

    placeholders = re.findall(
        r"(\{\{[^}]+\}\}|\[\s*(?:TBD|TODO|DATA\s+NEEDED|TO_CONFIRM)\s*[^\]]*\]|\bXX%)",
        text,
        re.I,
    )
    if placeholders:
        errors.append(f"UNRESOLVED_PLACEHOLDERS: {placeholders[:6]}")

    # Check fonts for Type 3 / unembedded glyphs via pdffonts when installed.
    type3_fonts: list[str] = []
    if shutil.which("pdffonts"):
        res = _run_cmd(["pdffonts", str(pdf_path)], timeout=20)
        if res.returncode == 0:
            for ln in res.stdout.splitlines()[2:]:
                if "Type 3" in ln:
                    type3_fonts.append(ln.split()[0])
    if type3_fonts:
        errors.append(f"TYPE3_FONT_DETECTED: {type3_fonts} (bitmap fonts fail ATS parsing).")

    # Scan clickable URI annotations (pypdf or PDF stream scan).
    uris: list[str] = []
    if HAS_PYPDF and PdfReader is not None:
        try:
            reader = PdfReader(str(pdf_path))
            for page in reader.pages:
                for annot in page.get("/Annots") or []:
                    obj = annot.get_object()
                    act = obj.get("/A") if hasattr(obj, "get") else None
                    if act and "/URI" in act:
                        uris.append(str(act["/URI"]))
        except Exception:
            pass
    if not uris:
        raw_bytes = pdf_path.read_bytes()
        for m in re.finditer(rb"/URI\s*\(([^)]+)\)", raw_bytes):
            uris.append(m.group(1).decode("latin-1", "replace"))
        for sm in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw_bytes, re.S):
            try:
                dec = zlib.decompress(sm.group(1))
            except Exception:
                continue
            for m in re.finditer(rb"/URI\s*\(([^)]+)\)", dec):
                uris.append(m.group(1).decode("latin-1", "replace"))
    uris = list(dict.fromkeys(uris))

    # Sparse last-page check (orphan spillover on page 2+)
    sparse_last_page = False
    if pages > 1:
        last_txt = extract_text_pdf(pdf_path, pages_spec=str(pages), layout=True, backend=backend).get("text") or ""
        non_empty_lines = [ln for ln in last_txt.splitlines() if ln.strip()]
        if len(non_empty_lines) < 6:
            sparse_last_page = True
            warnings.append(f"SPARSE_LAST_PAGE: page {pages} has only {len(non_empty_lines)} non-empty line(s); tighten spacing or bullet conciseness.")

    return {
        "status": "FAIL" if errors else ("WARN" if warnings else "PASS"),
        "pdf": str(pdf_path),
        "pages": pages,
        "size_bytes": pdf_path.stat().st_size,
        "word_count": len(text.split()),
        "uri_links": uris,
        "type3_fonts": type3_fonts,
        "sparse_last_page": sparse_last_page,
        "errors": errors,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Overleaf LaTeX template renderer, compiler, and PDF editing toolkit."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check-tools", help="Report available pypdf, templates, and LaTeX/PDF CLI binaries.")

    p_tpl = sub.add_parser("templates", help="List built-in Overleaf templates and placeholders.")
    p_tpl.add_argument("--name", help="Optional template name/path to inspect placeholders.")

    p_render = sub.add_parser("render", help="Render an Overleaf .tex template from a JSON file.")
    p_render.add_argument("--template", required=True, help="Template alias (resume_overleaf, cover_letter_overleaf, article_report_overleaf) or .tex path.")
    p_render.add_argument("--json", required=True, dest="json_path", help="Input JSON content file.")
    p_render.add_argument("--out", required=True, help="Output .tex path.")
    p_render.add_argument("--compile-pdf", help="Optionally compile rendered .tex directly to this PDF path.")
    p_render.add_argument("--bundle-zip", help="Optionally package rendered .tex into an Overleaf-ready .zip archive (with main.tex).")
    p_render.add_argument("--engine", default="pdflatex", choices=("pdflatex", "lualatex", "xelatex"))
    p_render.add_argument("--passes", type=int, default=2)
    p_render.add_argument("--png-dir", help="Optional directory to render PNG previews when --compile-pdf is used.")
    p_render.add_argument("--dpi", type=int, default=150)
    p_render.add_argument("--fit-pages", type=int, default=None, help="Bounded autofit target page count (tightens margin/spacing without dropping content).")
    p_render.add_argument("--chmod", help="Optional octal file permissions to apply (e.g., 0600).")
    p_render.add_argument("--allow-unresolved", action="store_true", help="Do not fail if {{PLACEHOLDER}} tokens remain.")

    p_comp = sub.add_parser("compile", help="Compile a standalone .tex, Overleaf directory, or .zip project.")
    p_comp.add_argument("input", help="Path to .tex file, Overleaf project directory, or .zip archive.")
    p_comp.add_argument("--main", help="Main .tex path relative to project root when compiling a dir or .zip.")
    p_comp.add_argument("--out", help="Output PDF path.")
    p_comp.add_argument("--engine", default="pdflatex", choices=("pdflatex", "lualatex", "xelatex"))
    p_comp.add_argument("--passes", type=int, default=2, help="Number of LaTeX passes (default: 2).")
    p_comp.add_argument("--keep-aux", action="store_true", help="Keep .aux/.log/.out files alongside output.")
    p_comp.add_argument("--png-dir", help="Optional directory to write pdftoppm PNG page previews.")
    p_comp.add_argument("--dpi", type=int, default=150)
    p_comp.add_argument("--chmod", help="Optional octal file permissions (e.g., 0600).")

    p_info = sub.add_parser("info", help="Print PDF metadata, page count, and page size.")
    p_info.add_argument("pdf", help="Path to PDF file.")
    p_info.add_argument("--backend", default="auto", choices=("auto", "pypdf", "cli"))

    p_text = sub.add_parser("extract-text", help="Extract text and word/character counts from a PDF.")
    p_text.add_argument("pdf", help="Path to PDF file.")
    p_text.add_argument("--pages", help="1-based page range, e.g., '1,3-5'.")
    p_text.add_argument("--out", help="Optional path to write extracted UTF-8 text.")
    p_text.add_argument("--no-layout", action="store_true", help="Disable pdftotext -layout mode.")
    p_text.add_argument("--quiet-text", action="store_true", help="Omit full text body from JSON output.")
    p_text.add_argument("--backend", default="auto", choices=("auto", "pypdf", "cli"))

    p_png = sub.add_parser("render-pages", help="Render PDF pages to PNG images via pdftoppm for visual QA.")
    p_png.add_argument("pdf", help="Path to PDF file.")
    p_png.add_argument("--out-dir", required=True, help="Output directory for PNG images.")
    p_png.add_argument("--prefix", help="Output PNG filename prefix (default: PDF stem).")
    p_png.add_argument("--dpi", type=int, default=150)
    p_png.add_argument("--first-page", type=int)
    p_png.add_argument("--last-page", type=int)
    p_png.add_argument("--chmod", help="Optional octal file permissions (e.g., 0600).")

    p_merge = sub.add_parser("merge", help="Merge multiple PDF files into one PDF.")
    p_merge.add_argument("inputs", nargs="+", help="Input PDF files in order.")
    p_merge.add_argument("--out", required=True, help="Output merged PDF path.")
    p_merge.add_argument("--backend", default="auto", choices=("auto", "pypdf", "cli"))
    p_merge.add_argument("--chmod", help="Optional octal file permissions (e.g., 0600).")

    p_split = sub.add_parser("split", help="Select pages into a new PDF or split every page into separate PDFs.")
    p_split.add_argument("pdf", help="Input PDF path.")
    p_split.add_argument("--pages", help="1-based page spec, e.g., '1,3-5,last'.")
    p_split.add_argument("--out", help="Output PDF when selecting pages into one file.")
    p_split.add_argument("--every-page", action="store_true", help="Write one PDF per page into --out-dir.")
    p_split.add_argument("--out-dir", help="Output directory for --every-page.")
    p_split.add_argument("--prefix", default="page")
    p_split.add_argument("--backend", default="auto", choices=("auto", "pypdf", "cli"))
    p_split.add_argument("--chmod", help="Optional octal file permissions (e.g., 0600).")

    p_rot = sub.add_parser("rotate", help="Rotate PDF pages by a multiple of 90 degrees.")
    p_rot.add_argument("pdf", help="Input PDF path.")
    p_rot.add_argument("--angle", required=True, type=int, help="Rotation angle (90, 180, 270, -90).")
    p_rot.add_argument("--pages", help="Optional 1-based page spec (default: all pages).")
    p_rot.add_argument("--out", required=True, help="Output PDF path.")
    p_rot.add_argument("--backend", default="auto", choices=("auto", "pypdf", "cli"))
    p_rot.add_argument("--chmod", help="Optional octal file permissions (e.g., 0600).")

    p_wm = sub.add_parser("watermark", help="Overlay a text watermark or overlay PDF onto target pages.")
    p_wm.add_argument("pdf", help="Input PDF path.")
    p_wm.add_argument("--out", required=True, help="Output PDF path.")
    p_wm.add_argument("--text", help="Watermark text string.")
    p_wm.add_argument("--watermark-pdf", help="Overlay PDF file to merge onto target pages.")
    p_wm.add_argument("--pages", help="Optional 1-based page spec (default: all pages).")
    p_wm.add_argument("--angle", type=float, default=45.0)
    p_wm.add_argument("--font-size", type=int, default=44)
    p_wm.add_argument("--gray", type=float, default=0.82, help="Grayscale brightness 0.0 (black) to 1.0 (white).")
    p_wm.add_argument("--position", default="diagonal", choices=("diagonal", "footer"))
    p_wm.add_argument("--backend", default="auto", choices=("auto", "pypdf", "cli"))
    p_wm.add_argument("--chmod", help="Optional octal file permissions (e.g., 0600).")

    p_cmp = sub.add_parser("compress", help="Compress a PDF via Ghostscript (or pypdf fallback).")
    p_cmp.add_argument("pdf", help="Input PDF path.")
    p_cmp.add_argument("--out", required=True, help="Output compressed PDF path.")
    p_cmp.add_argument("--preset", default="ebook", choices=("screen", "ebook", "printer", "prepress", "default"))
    p_cmp.add_argument("--backend", default="auto", choices=("auto", "pypdf", "cli"))
    p_cmp.add_argument("--chmod", help="Optional octal file permissions (e.g., 0600).")

    p_conv = sub.add_parser("convert", help="Convert docx/odt/rtf/html/txt/csv/svg to PDF via LibreOffice.")
    p_conv.add_argument("input", help="Input document path.")
    p_conv.add_argument("--out", help="Output PDF file path.")
    p_conv.add_argument("--out-dir", help="Output directory (uses input stem + .pdf).")
    p_conv.add_argument("--chmod", help="Optional octal file permissions (e.g., 0600).")

    p_wc = sub.add_parser("count-words", help="Check whitespace word count, hyphen-split word count, and char count.")
    p_wc.add_argument("--text", help="Inline text string.")
    p_wc.add_argument("--file", help="Input .txt, .md, .tex, or .pdf file.")
    p_wc.add_argument("--max-words", type=int)
    p_wc.add_argument("--max-chars", type=int)
    p_wc.add_argument("--strict", action="store_true", help="Exit non-zero if any limit is exceeded.")

    p_ats = sub.add_parser("check-ats", help="Verify PDF text-layer extractability, zero Type 3 fonts, zero ligatures, clickable links, and page balance.")
    p_ats.add_argument("pdf", help="Path to PDF file.")
    p_ats.add_argument("--backend", default="auto", choices=("auto", "pypdf", "cli"))
    p_ats.add_argument("--strict", action="store_true", help="Exit 1 if status is FAIL.")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        if args.command == "check-tools":
            print(json.dumps(check_tools(), indent=2))
            return 0

        if args.command == "templates":
            if args.name:
                tpath = _resolve_template(args.name)
                placeholders = sorted(set(_PLACEHOLDER_RE.findall(tpath.read_text(encoding="utf-8"))))
                print(json.dumps({"template": str(tpath), "placeholders": placeholders}, indent=2))
            else:
                items = []
                for p in sorted(TEMPLATES_DIR.glob("*.tex")):
                    phs = sorted(set(_PLACEHOLDER_RE.findall(p.read_text(encoding="utf-8"))))
                    items.append({"name": p.stem, "path": str(p), "placeholders": phs})
                print(json.dumps({"templates": items}, indent=2))
            return 0

        if args.command == "render":
            chmod_mode = _parse_chmod(args.chmod)
            tpath = _resolve_template(args.template)
            data = json.loads(Path(args.json_path).read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Input JSON root must be an object.")
            rendered_tex, unresolved = render_template(tpath, data, allow_unresolved=args.allow_unresolved)
            out_tex = Path(args.out).resolve()
            _atomic_write_bytes(out_tex, rendered_tex.encode("utf-8"), chmod_mode=chmod_mode)

            result: dict[str, Any] = {
                "status": "ok",
                "template": str(tpath),
                "output_tex": str(out_tex),
                "unresolved_placeholders": unresolved,
            }
            if args.bundle_zip:
                zip_path = Path(args.bundle_zip).resolve()
                _ensure_parent(zip_path)
                with tempfile.NamedTemporaryFile(prefix=".bundle_", suffix=".zip", dir=str(zip_path.parent), delete=False) as tf:
                    tmp_zip = Path(tf.name)
                try:
                    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                        zf.writestr("main.tex", rendered_tex.encode("utf-8"))
                    _apply_chmod(tmp_zip, chmod_mode)
                    os.replace(tmp_zip, zip_path)
                except Exception:
                    tmp_zip.unlink(missing_ok=True)
                    raise
                result["bundle_zip"] = str(zip_path)

            if args.compile_pdf:
                comp_res = compile_latex(
                    out_tex,
                    out_pdf=Path(args.compile_pdf).resolve(),
                    engine=args.engine,
                    passes=args.passes,
                    png_dir=Path(args.png_dir).resolve() if args.png_dir else None,
                    dpi=args.dpi,
                    chmod_mode=chmod_mode,
                )
                if args.fit_pages and int(comp_res.get("pages") or 0) > args.fit_pages:
                    # Bounded autofit: tighten margins/font without dropping any candidate facts or keywords.
                    for step_margin, step_font in (("0.48in", "10pt"), ("0.44in", "10pt"), ("0.40in", "10pt")):
                        trial = dict(data)
                        trial["margin"] = step_margin
                        trial["font_size"] = step_font
                        rendered_tex, unresolved = render_template(tpath, trial, allow_unresolved=args.allow_unresolved)
                        _atomic_write_bytes(out_tex, rendered_tex.encode("utf-8"), chmod_mode=chmod_mode)
                        comp_res = compile_latex(
                            out_tex,
                            out_pdf=Path(args.compile_pdf).resolve(),
                            engine=args.engine,
                            passes=args.passes,
                            png_dir=Path(args.png_dir).resolve() if args.png_dir else None,
                            dpi=args.dpi,
                            chmod_mode=chmod_mode,
                        )
                        result["autofit_applied"] = {"margin": step_margin, "font_size": step_font}
                        if int(comp_res.get("pages") or 0) <= args.fit_pages:
                            break
                result["compile"] = comp_res
            print(json.dumps(result, indent=2))
            return 0

        if args.command == "compile":
            chmod_mode = _parse_chmod(args.chmod)
            res = compile_latex(
                Path(args.input).resolve(),
                out_pdf=Path(args.out).resolve() if args.out else None,
                main_tex_rel=args.main,
                engine=args.engine,
                passes=args.passes,
                keep_aux=args.keep_aux,
                png_dir=Path(args.png_dir).resolve() if args.png_dir else None,
                dpi=args.dpi,
                chmod_mode=chmod_mode,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "info":
            pdf_path = Path(args.pdf).resolve()
            if not pdf_path.exists():
                raise FileNotFoundError(f"PDF not found: {pdf_path}")
            print(json.dumps({"status": "ok", **_pdfinfo_dict(pdf_path, backend=args.backend)}, indent=2))
            return 0

        if args.command == "extract-text":
            pdf_path = Path(args.pdf).resolve()
            if not pdf_path.exists():
                raise FileNotFoundError(f"PDF not found: {pdf_path}")
            res = extract_text_pdf(
                pdf_path,
                pages_spec=args.pages,
                layout=not args.no_layout,
                backend=args.backend,
            )
            if args.out:
                out_txt = Path(args.out).resolve()
                _atomic_write_bytes(out_txt, (res["text"] + "\n").encode("utf-8"))
                res["output_text_file"] = str(out_txt)
            if args.quiet_text or args.out:
                res.pop("text", None)
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "render-pages":
            chmod_mode = _parse_chmod(args.chmod)
            pdf_path = Path(args.pdf).resolve()
            if not pdf_path.exists():
                raise FileNotFoundError(f"PDF not found: {pdf_path}")
            out_dir = Path(args.out_dir).resolve()
            pngs = _render_pdf_pages(
                pdf_path,
                out_dir,
                prefix=args.prefix or pdf_path.stem,
                dpi=args.dpi,
                first_page=args.first_page,
                last_page=args.last_page,
                chmod_mode=chmod_mode,
            )
            print(json.dumps({"status": "ok", "pdf": str(pdf_path), "dpi": args.dpi, "png_pages": pngs}, indent=2))
            return 0

        if args.command == "merge":
            chmod_mode = _parse_chmod(args.chmod)
            res = merge_pdfs(
                [Path(p).resolve() for p in args.inputs],
                Path(args.out).resolve(),
                backend=args.backend,
                chmod_mode=chmod_mode,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "split":
            chmod_mode = _parse_chmod(args.chmod)
            res = split_pdf(
                Path(args.pdf).resolve(),
                pages_spec=args.pages,
                out_pdf=Path(args.out).resolve() if args.out else None,
                every_page=args.every_page,
                out_dir=Path(args.out_dir).resolve() if args.out_dir else None,
                prefix=args.prefix,
                backend=args.backend,
                chmod_mode=chmod_mode,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "rotate":
            chmod_mode = _parse_chmod(args.chmod)
            res = rotate_pdf(
                Path(args.pdf).resolve(),
                angle=args.angle,
                out_pdf=Path(args.out).resolve(),
                pages_spec=args.pages,
                backend=args.backend,
                chmod_mode=chmod_mode,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "watermark":
            chmod_mode = _parse_chmod(args.chmod)
            res = watermark_pdf(
                Path(args.pdf).resolve(),
                out_pdf=Path(args.out).resolve(),
                text=args.text,
                watermark_pdf_path=Path(args.watermark_pdf).resolve() if args.watermark_pdf else None,
                pages_spec=args.pages,
                angle=args.angle,
                font_size=args.font_size,
                gray=args.gray,
                position=args.position,
                backend=args.backend,
                chmod_mode=chmod_mode,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "compress":
            chmod_mode = _parse_chmod(args.chmod)
            res = compress_pdf(
                Path(args.pdf).resolve(),
                out_pdf=Path(args.out).resolve(),
                preset=args.preset,
                backend=args.backend,
                chmod_mode=chmod_mode,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "convert":
            chmod_mode = _parse_chmod(args.chmod)
            res = convert_to_pdf(
                Path(args.input).resolve(),
                out_pdf=Path(args.out).resolve() if args.out else None,
                out_dir=Path(args.out_dir).resolve() if args.out_dir else None,
                chmod_mode=chmod_mode,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "check-ats":
            res = check_ats_pdf(Path(args.pdf).resolve(), backend=args.backend)
            print(json.dumps(res, indent=2))
            return 1 if (args.strict and res["status"] == "FAIL") else 0

        if args.command == "count-words":
            if args.text is not None:
                text = args.text
            elif args.file:
                fpath = Path(args.file).resolve()
                if not fpath.exists():
                    raise FileNotFoundError(f"File not found: {fpath}")
                if fpath.suffix.lower() == ".pdf":
                    text = extract_text_pdf(fpath)["text"]
                else:
                    text = fpath.read_text(encoding="utf-8")
            else:
                text = sys.stdin.read()
            stats = _word_and_char_stats(text)
            violations: list[str] = []
            if args.max_words is not None:
                if stats["word_count_whitespace"] > args.max_words or stats["word_count_hyphen_split"] > args.max_words:
                    violations.append(
                        f"word count {stats['word_count_whitespace']} whitespace / {stats['word_count_hyphen_split']} hyphen-split exceeds max_words={args.max_words}"
                    )
            if args.max_chars is not None and stats["char_count"] > args.max_chars:
                violations.append(f"char count {stats['char_count']} exceeds max_chars={args.max_chars}")
            out = {"status": "error" if (violations and args.strict) else "ok", **stats, "violations": violations}
            print(json.dumps(out, indent=2))
            return 1 if (violations and args.strict) else 0

    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
