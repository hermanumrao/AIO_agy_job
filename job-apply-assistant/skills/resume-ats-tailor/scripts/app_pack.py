#!/usr/bin/env python3
"""Per-job customized application document pack orchestrator.

For every target job, manages a private folder under:
  <state_dir>/applications/YYYY-MM-DD_<company>_<role>/   (chmod 0700, files 0600)

Subcommands:
- init-pack: Saves sanitized JD snapshot, runs deterministic score-fit & audit-ats,
  auto-detects ALL required & high-value documents from form file inputs + JD prose
  (tailored resume, tailored cover letter, portfolio/project case-study brief,
  references sheet, technical/motivation statement, or user-provided files like
  transcripts/certifications), and writes grounded skeleton JSON inputs.
- build-pack: Runs deterministic lint-voice + verify-grounding against base resume
  & profile on every drafted document, compiles Overleaf .tex/.zip/.pdf via
  overleaf_pdf.py (with --fit-pages and --chmod 0600), verifies every PDF with
  check-ats --strict, renders PNGs for mandatory visual QA, computes before->after
  ATS coverage delta, and writes pack_manifest.json + tailoring_audit.md ready to
  plug straight into open_prefill.py batch_plan.json.
- pack-status: Reports pack completeness, SHA-256 hashes, QA status, and any
  missing user-supplied files.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parents[2]
AUDIT_CLI = SCRIPT_DIR / "resume_ats_audit.py"
OVERLEAF_CLI = PLUGIN_ROOT / "skills/overleaf-pdf-editor/scripts/overleaf_pdf.py"
DEFAULT_STATE_DIR = Path.home() / ".local" / "share" / "job-apply-assistant"

EXTRA_DOC_PATTERNS: tuple[tuple[str, str, re.Pattern[str], bool], ...] = (
    (
        "project_brief",
        "project_brief_overleaf",
        re.compile(r"\b(portfolio|work\s+sample|case\s+stud(?:y|ies)|project\s+(?:summary|brief|showcase)|architecture\s+sample)\b", re.I),
        True,  # agent can build from verified projects
    ),
    (
        "references_sheet",
        "references_overleaf",
        re.compile(r"\b(references?\s+(?:list|sheet|contact|document)|professional\s+references?|letters?\s+of\s+recommendation)\b", re.I),
        True,  # build ONLY if user-confirmed references exist in profile.json
    ),
    (
        "technical_statement",
        "article_report_overleaf",
        re.compile(r"\b(research\s+statement|statement\s+of\s+purpose|motivation\s+(?:letter|statement)|writing\s+sample|technical\s+essay|design\s+doc\s+sample)\b", re.I),
        True,
    ),
    (
        "transcript_or_cert",
        "user_provided_file",
        re.compile(r"\b(official\s+transcript|academic\s+transcript|unofficial\s+transcript|degree\s+certificate|diploma|work\s+permit|visa\s+copy|certification\s+pdf)\b", re.I),
        False,  # MUST be provided by user; never fabricated!
    ),
)


def slugify(text: str, max_len: int = 36) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", (text or "").strip()).strip("_")
    return (s[:max_len] or "item")


def pascal_slug(text: str, max_len: int = 28) -> str:
    parts = re.findall(r"[A-Za-z0-9]+", text or "")
    joined = "".join(p.capitalize() for p in parts)
    return (joined[:max_len] or "Item")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write_private_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o600)


def run_py(script: Path, args: list[str]) -> tuple[int, str, str]:
    res = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True, timeout=120)
    return res.returncode, res.stdout, res.stderr


def detect_required_documents(
    jd_text: str,
    inspected_record: dict[str, Any] | None,
    profile: dict[str, Any],
) -> list[dict[str, Any]]:
    """Always require tailored resume + cover letter, plus auto-detected extra documents."""
    docs: list[dict[str, Any]] = [
        {
            "doc_type": "tailored_resume",
            "template": "resume_ats_classic",
            "required": True,
            "generatable": True,
            "reason": "Per-job customized ATS-safe resume tailored strictly from verified candidate facts.",
        },
        {
            "doc_type": "tailored_cover_letter",
            "template": "cover_letter_overleaf",
            "required": True,
            "generatable": True,
            "reason": "Per-job concise tailored cover letter (PDF + plain text for ATS upload or cover note).",
        },
    ]

    # Inspect file upload fields from inspect_posting.py schema
    file_labels: list[str] = []
    for fld in (inspected_record or {}).get("fields") or []:
        ctrls = fld.get("controls") or []
        if any(c.get("type") == "file" for c in ctrls):
            lbl = f"{fld.get('label', '')} {fld.get('helper_text', '')}".strip()
            if lbl:
                file_labels.append(lbl)
                low = lbl.lower()
                if "cover" in low:
                    docs[1]["form_selector_hint"] = ctrls[0].get("id") or ctrls[0].get("name") or ""
                    docs[1]["accept"] = ctrls[0].get("accept") or ""
                elif "resume" in low or "cv" in low:
                    docs[0]["form_selector_hint"] = ctrls[0].get("id") or ctrls[0].get("name") or ""
                    docs[0]["accept"] = ctrls[0].get("accept") or ""

    combined_signal = "\n".join([jd_text, *file_labels])
    seen_types = {"tailored_resume", "tailored_cover_letter"}

    for doc_type, template, pattern, generatable in EXTRA_DOC_PATTERNS:
        m = pattern.search(combined_signal)
        if not m:
            continue
        if doc_type in seen_types:
            continue
        seen_types.add(doc_type)
        entry: dict[str, Any] = {
            "doc_type": doc_type,
            "template": template,
            "required": any(pattern.search(fl) for fl in file_labels),
            "generatable": generatable,
            "matched_signal": m.group(0),
            "reason": f"Detected '{m.group(0)}' in posting requirements or form upload fields.",
        }
        if doc_type == "references_sheet" and not (profile.get("references") or []):
            entry["needs_user_input"] = "User-confirmed reference contacts required in profile.json['references'] before rendering."
        if not generatable:
            entry["needs_user_input"] = "Authentic candidate-supplied document required (never fabricated)."
        docs.append(entry)

    # Optionally include a concise Work Samples / Project Brief when helpful & enabled in profile
    prefs = profile.get("preferences") or {}
    if prefs.get("generate_project_brief_when_helpful") and "project_brief" not in seen_types:
        docs.append({
            "doc_type": "project_brief",
            "template": "project_brief_overleaf",
            "required": False,
            "generatable": True,
            "reason": "Optional 1-page verified engineering work-samples brief enabled by profile preference.",
        })

    return docs


def load_jd_source(jd_path: Path) -> tuple[str, dict[str, Any] | None]:
    raw = jd_path.read_text(encoding="utf-8", errors="replace")
    if jd_path.suffix.lower() == ".json":
        obj = json.loads(raw)
        rec = obj[0] if isinstance(obj, list) and obj else (obj if isinstance(obj, dict) else {})
        return str(rec.get("overview_text") or raw), rec if isinstance(rec, dict) else None
    return raw, None


def init_pack(
    *,
    state_dir: Path,
    company: str,
    role: str,
    jd_path: Path,
    base_resume: Path,
    profile_path: Path | None,
    application_url: str = "",
) -> dict[str, Any]:
    profile: dict[str, Any] = {}
    if profile_path and profile_path.is_file():
        profile = json.loads(profile_path.read_text(encoding="utf-8"))

    jd_text, inspected = load_jd_source(jd_path)
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    folder_name = f"{today}_{slugify(company, 24)}_{slugify(role, 28)}"
    pack_dir = state_dir / "applications" / folder_name
    pack_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(pack_dir, 0o700)

    # Save immutable JD snapshot
    jd_md_path = pack_dir / "jd.md"
    write_private_text(jd_md_path, f"# {company} — {role}\n\nURL: {application_url or (inspected or {}).get('application_url', '')}\n\n{jd_text}\n")
    if inspected is not None:
        write_private_text(pack_dir / "jd_snapshot.json", json.dumps(inspected, indent=2, ensure_ascii=False))

    # Run deterministic baseline score-fit & audit-ats
    fit_args = ["score-fit", "--resume", str(base_resume), "--jd", str(jd_md_path)]
    if profile_path and profile_path.is_file():
        fit_args.extend(["--profile", str(profile_path)])
    rc_f, out_f, err_f = run_py(AUDIT_CLI, fit_args)
    fit_data = json.loads(out_f) if rc_f == 0 and out_f.strip() else {"error": err_f}

    rc_a, out_a, err_a = run_py(AUDIT_CLI, ["audit-ats", "--resume", str(base_resume), "--jd", str(jd_md_path)])
    ats_base = json.loads(out_a) if rc_a == 0 and out_a.strip() else {"error": err_a}

    required_docs = detect_required_documents(jd_text, inspected, profile)
    audit_payload = {
        "company": company,
        "role": role,
        "application_url": application_url or (inspected or {}).get("application_url", ""),
        "baseline_fit": fit_data,
        "baseline_ats": ats_base,
        "required_documents": required_docs,
    }
    write_private_text(pack_dir / "fit_audit.json", json.dumps(audit_payload, indent=2, ensure_ascii=False))

    # Build standardized output filename prefix (LastnameFirstname_Doc_Company_Role)
    first = str(profile.get("first_name") or "").strip()
    last = str(profile.get("last_name") or "").strip()
    cand_tag = f"{pascal_slug(last, 16)}{pascal_slug(first, 16)}" if (first or last) else "Candidate"
    role_tag = pascal_slug(role, 22)
    comp_tag = pascal_slug(company, 20)
    full_name = " ".join(x for x in (first, str(profile.get("middle_name") or "").strip(), last) if x)
    paper = str((profile.get("writing_rules") or {}).get("paper_size") or "letterpaper")
    links = {k: v for k, v in (profile.get("links") or {}).items() if v}
    phone = str(profile.get("phone_display") or profile.get("phone_number") or "").strip()

    base_header = {
        "paper": paper,
        "full_name": full_name,
        "headline": str(profile.get("headline") or ""),
        "location": str(profile.get("location") or ""),
        "phone": phone,
        "email": str(profile.get("email") or ""),
        "links": links,
    }

    # Pre-seed grounded draft skeleton JSONs (only if absent so re-init doesn't clobber edits)
    resume_in = pack_dir / "resume_input.json"
    if not resume_in.exists():
        write_private_text(resume_in, json.dumps({
            **base_header,
            "font_size": "10pt",
            "margin": "0.55in",
            "section_order": ["summary", "experience", "projects", "skills", "education"],
            "summary": "",
            "experience": [],
            "projects": [],
            "education": profile.get("education") or [],
            "skills": {},
        }, indent=2, ensure_ascii=False))

    cl_in = pack_dir / "cover_letter_input.json"
    if not cl_in.exists():
        write_private_text(cl_in, json.dumps({
            **base_header,
            "font_size": "11pt",
            "margin": "0.85in",
            "date": dt.date.today().strftime("%B %d, %Y"),
            "recipient": {"name": "Hiring Team", "company": company},
            "role": role,
            "company": company,
            "salutation": "Dear Hiring Team,",
            "paragraphs": [],
            "closing": "Sincerely,",
        }, indent=2, ensure_ascii=False))

    for d in required_docs:
        if d["doc_type"] == "project_brief":
            pb_in = pack_dir / "project_brief_input.json"
            if not pb_in.exists():
                write_private_text(pb_in, json.dumps({
                    **base_header,
                    "role": role,
                    "company": company,
                    "intro": "",
                    "case_studies": [],
                }, indent=2, ensure_ascii=False))
        elif d["doc_type"] == "references_sheet":
            ref_in = pack_dir / "references_input.json"
            if not ref_in.exists():
                write_private_text(ref_in, json.dumps({
                    **base_header,
                    "role": role,
                    "company": company,
                    "references": profile.get("references") or [],
                }, indent=2, ensure_ascii=False))
        elif d["doc_type"] == "technical_statement":
            ts_in = pack_dir / "technical_statement_input.json"
            if not ts_in.exists():
                write_private_text(ts_in, json.dumps({
                    "title": f"Technical Statement — {role}",
                    "subtitle": company,
                    "author": full_name,
                    "date": dt.date.today().strftime("%B %d, %Y"),
                    "abstract": "",
                    "sections": [],
                }, indent=2, ensure_ascii=False))

    manifest = {
        "schema_version": "2.1",
        "status": "initialized",
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "company": company,
        "role": role,
        "application_url": application_url or (inspected or {}).get("application_url", ""),
        "pack_dir": str(pack_dir),
        "base_resume": str(base_resume),
        "profile_path": str(profile_path) if profile_path else "",
        "filename_prefix": f"{cand_tag}_{comp_tag}_{role_tag}",
        "required_documents": required_docs,
        "artifacts": {},
    }
    write_private_text(pack_dir / "pack_manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    return manifest


def _extract_plain_for_audit(doc_type: str, data: dict[str, Any]) -> str:
    """Convert structured JSON input into clean prose/bullets for lint-voice & verify-grounding."""
    lines: list[str] = []
    if doc_type == "tailored_resume":
        if data.get("summary"):
            lines.append(str(data["summary"]))
        for exp in data.get("experience") or []:
            if isinstance(exp, dict):
                lines.append(f"{exp.get('company', '')} {exp.get('role', '')} {exp.get('dates', '')}")
                for b in exp.get("bullets") or []:
                    lines.append(f"- {b}")
        for proj in data.get("projects") or []:
            if isinstance(proj, dict):
                lines.append(f"{proj.get('name', '')} {proj.get('tech', '')}")
                for b in proj.get("bullets") or []:
                    lines.append(f"- {b}")
        skills = data.get("skills")
        if isinstance(skills, dict):
            for k, v in skills.items():
                vals = ", ".join(v) if isinstance(v, list) else str(v)
                lines.append(f"{k}: {vals}")
    elif doc_type == "tailored_cover_letter":
        paras = data.get("paragraphs") or []
        lines.extend(str(p) for p in paras if str(p).strip())
    elif doc_type == "project_brief":
        if data.get("intro"):
            lines.append(str(data["intro"]))
        for cs in data.get("case_studies") or data.get("projects") or []:
            if isinstance(cs, dict):
                for k in ("name", "tech", "problem", "architecture", "tradeoffs", "outcome"):
                    if cs.get(k):
                        lines.append(str(cs[k]))
                for b in cs.get("bullets") or []:
                    lines.append(f"- {b}")
    elif doc_type == "technical_statement":
        if data.get("abstract"):
            lines.append(str(data["abstract"]))
        for sec in data.get("sections") or []:
            if isinstance(sec, dict):
                for p in sec.get("paragraphs") or []:
                    lines.append(str(p))
                for b in sec.get("bullets") or []:
                    lines.append(f"- {b}")
    return "\n".join(lines).strip()


def build_pack(
    *,
    pack_dir: Path,
    sources: list[Path],
    allow_terms: list[str],
    blocklist_terms: list[str],
    resume_template: str = "resume_ats_classic",
    fit_resume_pages: int = 1,
    skip_compile: bool = False,
) -> dict[str, Any]:
    manifest_path = pack_dir / "pack_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"pack_manifest.json not found in {pack_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    jd_md = pack_dir / "jd.md"
    prefix = manifest.get("filename_prefix") or "Application"
    png_dir = pack_dir / "qa_pngs"
    png_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(png_dir, 0o700)

    eff_sources = list(sources)
    if not eff_sources:
        if manifest.get("base_resume") and Path(manifest["base_resume"]).is_file():
            eff_sources.append(Path(manifest["base_resume"]))
        if manifest.get("profile_path") and Path(manifest["profile_path"]).is_file():
            eff_sources.append(Path(manifest["profile_path"]))

    doc_specs = [
        ("tailored_resume", pack_dir / "resume_input.json", resume_template, f"{prefix}_Resume", "resume", fit_resume_pages),
        ("tailored_cover_letter", pack_dir / "cover_letter_input.json", "cover_letter_overleaf", f"{prefix}_CoverLetter", "cover_letter", 1),
        ("project_brief", pack_dir / "project_brief_input.json", "project_brief_overleaf", f"{prefix}_WorkSamples", "cover_letter", 2),
        ("references_sheet", pack_dir / "references_input.json", "references_overleaf", f"{prefix}_References", "answer", 1),
        ("technical_statement", pack_dir / "technical_statement_input.json", "article_report_overleaf", f"{prefix}_Statement", "cover_letter", 2),
    ]

    artifacts: dict[str, Any] = {}
    all_passed = True
    audit_lines = [
        f"# Tailoring & Verification Audit — {manifest['company']} ({manifest['role']})",
        "",
        f"Generated: {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}",
        "",
    ]

    for doc_type, in_json, tpl, stem, voice_mode, target_pages in doc_specs:
        if not in_json.is_file():
            continue
        data = json.loads(in_json.read_text(encoding="utf-8"))
        # Skip empty unauthored optional skeletons cleanly
        if doc_type == "tailored_resume" and not (data.get("experience") or data.get("projects")):
            continue
        if doc_type == "tailored_cover_letter" and not (data.get("paragraphs") or data.get("body")):
            continue
        if doc_type == "project_brief" and not (data.get("case_studies") or data.get("projects")):
            continue
        if doc_type == "references_sheet" and not (data.get("references")):
            continue
        if doc_type == "technical_statement" and not (data.get("sections")):
            continue

        plain = _extract_plain_for_audit(doc_type, data)
        plain_txt_path = pack_dir / f"{stem}.txt"
        write_private_text(plain_txt_path, plain + "\n")

        doc_report: dict[str, Any] = {
            "input_json": str(in_json),
            "plain_text": str(plain_txt_path),
            "template": tpl,
        }

        # 1. Deterministic human-voice anti-slop lint (skip for references sheet)
        if doc_type != "references_sheet":
            lv_args = ["lint-voice", "--file", str(plain_txt_path), "--doc-type", voice_mode, "--strict"]
            if jd_md.is_file():
                lv_args.extend(["--jd", str(jd_md)])
            rc_lv, out_lv, _ = run_py(AUDIT_CLI, lv_args)
            doc_report["lint_voice"] = json.loads(out_lv) if out_lv.strip() else {"status": "FAIL"}
            if rc_lv != 0:
                all_passed = False

        # 2. Deterministic anti-fabrication claim grounding against ground-truth sources
        if eff_sources and doc_type != "references_sheet":
            vg_args = ["verify-grounding", "--draft", str(plain_txt_path), "--source", *[str(s) for s in eff_sources], "--strict"]
            if allow_terms:
                vg_args.extend(["--allow", *allow_terms])
            if blocklist_terms:
                vg_args.extend(["--blocklist", *blocklist_terms])
            rc_vg, out_vg, _ = run_py(AUDIT_CLI, vg_args)
            doc_report["verify_grounding"] = json.loads(out_vg) if out_vg.strip() else {"status": "FAIL"}
            if rc_vg != 0:
                all_passed = False

        # 3. Render Overleaf .tex + .zip + compile PDF + check-ats + PNG visual QA previews
        tex_out = pack_dir / f"{stem}.tex"
        zip_out = pack_dir / f"{stem}_overleaf.zip"
        pdf_out = pack_dir / f"{stem}.pdf"
        ren_args = [
            "render", "--template", tpl, "--json", str(in_json),
            "--out", str(tex_out), "--bundle-zip", str(zip_out), "--chmod", "0600",
        ]
        if not skip_compile:
            ren_args.extend([
                "--compile-pdf", str(pdf_out),
                "--fit-pages", str(target_pages),
                "--png-dir", str(png_dir),
                "--dpi", "150",
            ])
        rc_r, out_r, err_r = run_py(OVERLEAF_CLI, ren_args)
        if rc_r != 0:
            doc_report["render_error"] = err_r or out_r
            all_passed = False
        else:
            ren_data = json.loads(out_r)
            doc_report["tex"] = str(tex_out)
            doc_report["overleaf_zip"] = str(zip_out)
            if not skip_compile and pdf_out.is_file():
                doc_report["pdf"] = str(pdf_out)
                doc_report["pdf_sha256"] = sha256_file(pdf_out)
                doc_report["pages"] = (ren_data.get("compile") or {}).get("pages")
                doc_report["png_pages"] = (ren_data.get("compile") or {}).get("png_pages") or []
                rc_chk, out_chk, _ = run_py(OVERLEAF_CLI, ["check-ats", str(pdf_out), "--strict"])
                doc_report["check_ats"] = json.loads(out_chk) if out_chk.strip() else {"status": "FAIL"}
                if rc_chk != 0:
                    all_passed = False

                if doc_type == "tailored_resume" and jd_md.is_file():
                    rc_after, out_after, _ = run_py(AUDIT_CLI, ["audit-ats", "--resume", str(pdf_out), "--jd", str(jd_md)])
                    if rc_after == 0 and out_after.strip():
                        doc_report["tailored_ats_audit"] = json.loads(out_after)

        artifacts[doc_type] = doc_report
        lv_st = (doc_report.get("lint_voice") or {}).get("status", "N/A")
        vg_st = (doc_report.get("verify_grounding") or {}).get("status", "N/A")
        ats_st = (doc_report.get("check_ats") or {}).get("status", "N/A")
        audit_lines.append(f"## {doc_type} (`{stem}`)")
        audit_lines.append(f"- Voice Lint: `{lv_st}` | Grounding: `{vg_st}` | PDF ATS Check: `{ats_st}` | Pages: `{doc_report.get('pages', 'N/A')}`")
        if doc_report.get("pdf"):
            audit_lines.append(f"- PDF: `{doc_report['pdf']}` (`sha256={doc_report.get('pdf_sha256', '')[:16]}...`)")
        if doc_report.get("png_pages"):
            audit_lines.append(f"- Visual QA PNGs (inspect with `read_file`): {doc_report['png_pages']}")
        audit_lines.append("")

    # Before -> After ATS coverage comparison when available
    fit_audit_path = pack_dir / "fit_audit.json"
    if fit_audit_path.is_file() and "tailored_resume" in artifacts and artifacts["tailored_resume"].get("tailored_ats_audit"):
        base_ats = (json.loads(fit_audit_path.read_text(encoding="utf-8")).get("baseline_ats") or {})
        after_ats = artifacts["tailored_resume"]["tailored_ats_audit"]
        b_score = (base_ats.get("scores") or {}).get("overall_100")
        a_score = (after_ats.get("scores") or {}).get("overall_100")
        b_cov = (base_ats.get("keywords") or {}).get("effective_required_coverage")
        a_cov = (after_ats.get("keywords") or {}).get("effective_required_coverage")
        manifest["ats_delta"] = {
            "before_overall_100": b_score,
            "after_overall_100": a_score,
            "before_required_coverage": b_cov,
            "after_required_coverage": a_cov,
            "remaining_missing": (after_ats.get("keywords") or {}).get("required_missing", []),
        }
        audit_lines.extend([
            "## ATS Delta (Before -> After Tailoring)",
            f"- Overall ATS Score: `{b_score}` -> `{a_score}`",
            f"- Required Keyword Effective Coverage: `{b_cov}` -> `{a_cov}`",
            f"- Honest Remaining Gaps (never fabricated): `{manifest['ats_delta']['remaining_missing']}`",
            "",
        ])

    # Ready-to-merge batch_plan.json snippet pointing to this job's custom PDFs
    plan_attachments: dict[str, Any] = {}
    if artifacts.get("tailored_resume", {}).get("pdf"):
        plan_attachments["resume_path"] = artifacts["tailored_resume"]["pdf"]
    if artifacts.get("tailored_cover_letter", {}).get("pdf"):
        plan_attachments["cover_letter_path"] = artifacts["tailored_cover_letter"]["pdf"]
    extra_pdfs = [
        {"doc_type": dt_k, "path": rep["pdf"]}
        for dt_k, rep in artifacts.items()
        if dt_k not in ("tailored_resume", "tailored_cover_letter") and rep.get("pdf")
    ]
    if extra_pdfs:
        plan_attachments["extra_attachments"] = extra_pdfs

    manifest["status"] = "verified_ready" if (all_passed and "tailored_resume" in artifacts) else "needs_fixes"
    manifest["built_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    manifest["artifacts"] = artifacts
    manifest["batch_plan_attachments"] = plan_attachments

    write_private_text(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False))
    write_private_text(pack_dir / "tailoring_audit.md", "\n".join(audit_lines))
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Create, verify, and compile per-job tailored application document packs.")
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR))
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-pack", help="Initialize a per-job application folder, run fit/ATS audit, and detect required docs.")
    p_init.add_argument("--company", required=True)
    p_init.add_argument("--role", required=True)
    p_init.add_argument("--jd", required=True, help="Path to JD text/md or inspect_posting.py JSON.")
    p_init.add_argument("--base-resume", required=True, help="Path to candidate's master/base resume.")
    p_init.add_argument("--profile", help="Path to profile.json (defaults to <state_dir>/profile.json if present).")
    p_init.add_argument("--url", default="", help="Direct job application URL.")

    p_build = sub.add_parser("build-pack", help="Lint, ground-check, compile Overleaf PDFs, and check-ats for all docs in a pack.")
    p_build.add_argument("--pack-dir", required=True)
    p_build.add_argument("--source", nargs="*", default=[], help="Ground-truth source files (defaults to base_resume + profile).")
    p_build.add_argument("--allow", nargs="*", default=[], help="User-approved additional terms/metrics.")
    p_build.add_argument("--blocklist", nargs="*", default=[], help="Confidential terms to block.")
    p_build.add_argument("--resume-template", default="resume_ats_classic")
    p_build.add_argument("--fit-resume-pages", type=int, default=1)
    p_build.add_argument("--skip-compile", action="store_true", help="Run audits & render .tex/.zip without invoking pdflatex.")
    p_build.add_argument("--strict", action="store_true", help="Exit 1 if status is not verified_ready.")

    p_st = sub.add_parser("pack-status", help="Show status, artifacts, and missing docs for an application pack.")
    p_st.add_argument("--pack-dir", required=True)

    args = parser.parse_args()
    state_dir = Path(args.state_dir).expanduser()

    try:
        if args.command == "init-pack":
            prof = Path(args.profile).expanduser() if args.profile else (state_dir / "profile.json")
            res = init_pack(
                state_dir=state_dir,
                company=args.company,
                role=args.role,
                jd_path=Path(args.jd).expanduser(),
                base_resume=Path(args.base_resume).expanduser(),
                profile_path=prof if prof.is_file() else None,
                application_url=args.url,
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0

        if args.command == "build-pack":
            res = build_pack(
                pack_dir=Path(args.pack_dir).expanduser(),
                sources=[Path(s).expanduser() for s in args.source],
                allow_terms=args.allow,
                blocklist_terms=args.blocklist,
                resume_template=args.resume_template,
                fit_resume_pages=args.fit_resume_pages,
                skip_compile=args.skip_compile,
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 1 if (args.strict and res["status"] != "verified_ready") else 0

        if args.command == "pack-status":
            mp = Path(args.pack_dir).expanduser() / "pack_manifest.json"
            if not mp.is_file():
                raise FileNotFoundError(f"pack_manifest.json not found: {mp}")
            print(mp.read_text(encoding="utf-8"))
            return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
