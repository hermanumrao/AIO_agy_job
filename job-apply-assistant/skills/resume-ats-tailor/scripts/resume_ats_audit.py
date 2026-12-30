#!/usr/bin/env python3
"""Deterministic zero-LLM ATS audit, human-voice anti-slop linter, claim-grounding
guardrail, 3-way job-fit scorer, and cross-JD keyword-trends analyzer.

Pure Python standard library (with optional pypdf / pdftotext fallback for PDFs).
Never fabricates missing metrics or hides parse failures.
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Lexicons & Pattern Tables
# ---------------------------------------------------------------------------

STANDARD_HEADINGS = (
    "summary", "profile", "objective", "experience", "work experience",
    "professional experience", "employment", "projects", "selected projects",
    "education", "skills", "technical skills", "core competencies",
    "certifications", "publications", "awards", "honors", "leadership",
)

AI_SLOP_PHRASES: tuple[str, ...] = (
    "delve", "tapestry", "testament", "spearheaded", "leveraged", "orchestrated",
    "utilized", "synergy", "synergistic", "cutting-edge", "game-changer",
    "results-driven", "detail-oriented", "self-starter", "thought leader",
    "rockstar", "ninja", "guru", "passionate about", "dynamic professional",
    "fast-paced environment", "proven track record", "hit the ground running",
    "value-add", "best-in-class", "world-class", "seamless", "seamlessly",
    "fostered", "navigated", "championed", "revolutionized", "transformed the landscape",
    "i hope this email finds you well", "i am writing to express my strong interest",
    "i am thrilled to apply", "excited to bring my unique blend", "resonates deeply",
    "aligns seamlessly", "in today's rapidly evolving",
)

PASSIVE_OPENERS_RE = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:responsible\s+for|worked\s+on|helped\s+(?:with|to)|"
    r"assisted\s+(?:in|with)|tasked\s+with|duties\s+included|involved\s+in|participated\s+in)\b",
    re.I,
)
PARTICIPIAL_RIDER_RE = re.compile(
    r",\s+(?:ensuring|driving|enabling|fostering|delivering|resulting\s+in|leveraging|"
    r"highlighting|underscoring|demonstrating|facilitating|streamlining)\b",
    re.I,
)
NOT_X_BUT_Y_RE = re.compile(
    r"\bnot\s+(?:only|just|merely)\s+[^.!?\n]{3,60},\s+but\s+(?:also\s+)?",
    re.I,
)
PLACEHOLDER_RE = re.compile(
    r"(\[\s*(?:TBD|TODO|DATA\s+NEEDED|TO_CONFIRM|VERIFY|INSERT|COMPANY|ROLE|METRIC)\s*[^\]]*\]|"
    r"\{\{[^}]+\}\}|\bXX%|\bX%\b|\bexample\.com\b|\b555-01\d\d\b)",
    re.I,
)
FIRST_PERSON_RE = re.compile(r"\b(?:I|me|my|mine|myself|we|our|ours)\b")
LIGATURE_RE = re.compile(r"[\ufb00-\ufb06]")
ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
METRIC_RE = re.compile(
    r"(?:[$€£₹]\s?\d[\d,]*(?:\.\d+)?\s*[kKmMbB]?\+?|"
    r"\b\d+(?:\.\d+)?\s*%|"
    r"\b\d+(?:\.\d+)?\s*[xX]\b|"
    r"\b\d[\d,]*(?:\.\d+)?\s*(?:ms|s|sec|secs|seconds|min|mins|minutes|hrs|hours|days|weeks|months|years|k|K|M|B|GB|TB|MB|QPS|RPS|TPS|users|customers|requests|pipelines|services|nodes|engineers|teams)\b|"
    r"\b\d[\d,]+\+)",
)
DATE_RANGE_RE = re.compile(
    r"\b(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|\d{4})\s*(?:[-–—]+|to)\s*"
    r"(?:Present|Current|Now|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|\d{4})\b",
    re.I,
)

# Common canonical tech/domain skill lexicon + conservative alias map for deterministic JD extraction.
SKILL_ALIASES: dict[str, tuple[str, ...]] = {
    "python": ("python", "python3"),
    "go": ("go", "golang"),
    "java": ("java",),
    "javascript": ("javascript", "js", "es6"),
    "typescript": ("typescript", "ts"),
    "c": ("c",),
    "c++": ("c++", "cpp"),
    "c#": ("c#", "csharp"),
    ".net": (".net", "dotnet", "asp.net"),
    "rust": ("rust",),
    "kotlin": ("kotlin",),
    "swift": ("swift",),
    "ruby": ("ruby", "rails", "ruby on rails"),
    "php": ("php",),
    "scala": ("scala",),
    "sql": ("sql", "postgresql", "postgres", "mysql", "sqlite", "mssql"),
    "postgresql": ("postgresql", "postgres"),
    "mysql": ("mysql",),
    "mongodb": ("mongodb", "mongo"),
    "redis": ("redis",),
    "elasticsearch": ("elasticsearch", "opensearch"),
    "kafka": ("kafka", "apache kafka"),
    "rabbitmq": ("rabbitmq",),
    "react": ("react", "reactjs", "react.js"),
    "next.js": ("next.js", "nextjs"),
    "vue": ("vue", "vuejs", "vue.js"),
    "angular": ("angular",),
    "node.js": ("node.js", "nodejs"),
    "django": ("django",),
    "fastapi": ("fastapi",),
    "flask": ("flask",),
    "spring boot": ("spring boot", "spring"),
    "graphql": ("graphql",),
    "rest api": ("rest", "rest api", "restful"),
    "grpc": ("grpc", "protobuf"),
    "docker": ("docker", "containers"),
    "kubernetes": ("kubernetes", "k8s"),
    "terraform": ("terraform", "iac"),
    "aws": ("aws", "amazon web services"),
    "gcp": ("gcp", "google cloud", "google cloud platform"),
    "azure": ("azure", "microsoft azure"),
    "linux": ("linux", "unix"),
    "ci/cd": ("ci/cd", "cicd", "github actions", "jenkins", "gitlab ci"),
    "git": ("git", "github", "gitlab"),
    "playwright": ("playwright",),
    "selenium": ("selenium",),
    "pytorch": ("pytorch",),
    "tensorflow": ("tensorflow",),
    "scikit-learn": ("scikit-learn", "sklearn"),
    "pandas": ("pandas",),
    "numpy": ("numpy",),
    "spark": ("spark", "pyspark", "apache spark"),
    "airflow": ("airflow", "apache airflow"),
    "dbt": ("dbt",),
    "bigquery": ("bigquery",),
    "snowflake": ("snowflake",),
    "databricks": ("databricks",),
    "llm": ("llm", "llms", "large language models", "rag", "langchain"),
    "machine learning": ("machine learning", "ml"),
    "deep learning": ("deep learning",),
    "nlp": ("nlp", "natural language processing"),
    "computer vision": ("computer vision", "opencv"),
    "distributed systems": ("distributed systems", "microservices"),
    "observability": ("observability", "opentelemetry", "prometheus", "grafana", "datadog"),
    "security": ("security", "oauth", "oauth2", "jwt", "owasp"),
    "agile": ("agile", "scrum"),
    "system design": ("system design", "architecture"),
    "testing": ("unit testing", "integration testing", "pytest", "jest", "tdd"),
}

SOFT_SKILLS = frozenset({
    "communication", "teamwork", "collaboration", "leadership", "problem solving",
    "ownership", "adaptability", "agile", "mentoring", "stakeholder management",
})

REQUIRED_SECTION_RE = re.compile(
    r"(?:requirements?|qualifications?|what\s+you(?:'ll|\s+will)?\s+bring|must\s+have|"
    r"minimum\s+qualifications?|who\s+you\s+are|what\s+we(?:'re|\s+are)\s+looking\s+for)",
    re.I,
)
PREFERRED_SECTION_RE = re.compile(
    r"(?:nice\s+to\s+have|preferred\s+qualifications?|bonus\s+points?|plus(?:es)?|optional|preferred)",
    re.I,
)
YOE_REQ_RE = re.compile(r"\b(\d{1,2})\+?\s*(?:-\s*\d{1,2}\s*)?years?\s+(?:of\s+)?(?:professional\s+|industry\s+|relevant\s+|software\s+)?experience\b", re.I)


# ---------------------------------------------------------------------------
# Text Loading & Boundary Matching
# ---------------------------------------------------------------------------


def normalize_text(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text or "")
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower()


def contains_term(text: str, term: str) -> bool:
    """Boundary-aware match supporting C, C++, C#, .NET, Node.js, AI, ML, QA, SRE."""
    needle = normalize_text(term).strip()
    if not needle:
        return False
    hay = normalize_text(text)
    if len(needle) <= 4 or any(ch in needle for ch in ("+", "#", ".", "/")):
        pat = rf"(?<![a-z0-9+#./]){re.escape(needle)}(?![a-z0-9+#])"
        return bool(re.search(pat, hay))
    flex = re.sub(r"[\s\-]+", r"[\\s\\-]+", re.escape(needle).replace(r"\ ", " ").replace(r"\-", "-"))
    pat = rf"(?<![a-z0-9+#]){flex}(?![a-z0-9+#])"
    return bool(re.search(pat, hay))


def extract_text_from_path(path: Path) -> tuple[str, dict[str, Any]]:
    """Read text from .pdf, .json, .md, .txt, or .tex without external deps."""
    meta: dict[str, Any] = {"path": str(path), "suffix": path.suffix.lower(), "size_bytes": path.stat().st_size}
    suf = path.suffix.lower()
    if suf == ".pdf":
        text = ""
        extractor = "none"
        if shutil.which("pdftotext"):
            res = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, timeout=30)
            if res.returncode == 0:
                text = res.stdout
                extractor = "pdftotext"
        if not text:
            try:
                from pypdf import PdfReader  # type: ignore
                reader = PdfReader(str(path))
                text = "\n".join((p.extract_text() or "") for p in reader.pages)
                meta["pages"] = len(reader.pages)
                extractor = "pypdf"
            except Exception:
                pass
        if "pages" not in meta and shutil.which("pdfinfo"):
            res = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, timeout=15)
            m = re.search(r"^Pages:\s*(\d+)", res.stdout, re.M)
            if m:
                meta["pages"] = int(m.group(1))
        meta["extractor"] = extractor
        return text, meta

    raw = path.read_text(encoding="utf-8", errors="replace")
    if suf == ".json":
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and "overview_text" in obj:
                return str(obj["overview_text"]), meta
            if isinstance(obj, list) and obj and isinstance(obj[0], dict) and "overview_text" in obj[0]:
                return str(obj[0]["overview_text"]), meta
            return json.dumps(obj, indent=2, ensure_ascii=False), meta
        except Exception:
            return raw, meta
    return raw, meta


def split_resume_sections(text: str) -> dict[str, str]:
    """Partition resume text into normalized section buckets (header, skills, experience, etc.)."""
    sections: dict[str, list[str]] = {"header": []}
    current = "header"
    for ln in text.splitlines():
        stripped = ln.strip()
        clean_hdr = re.sub(r"^#+\s*", "", stripped).strip(": ").lower()
        if stripped and len(clean_hdr) <= 36 and clean_hdr in STANDARD_HEADINGS:
            if "skill" in clean_hdr or "competenc" in clean_hdr:
                current = "skills"
            elif "experienc" in clean_hdr or "employ" in clean_hdr:
                current = "experience"
            elif "project" in clean_hdr:
                current = "projects"
            elif "educat" in clean_hdr:
                current = "education"
            elif "summar" in clean_hdr or "profil" in clean_hdr or "objectiv" in clean_hdr:
                current = "summary"
            else:
                current = clean_hdr
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(ln)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def extract_jd_keywords(jd_text: str) -> dict[str, list[str]]:
    """Split recognized JD skills into required vs preferred buckets with frequency ordering."""
    req_lines: list[str] = []
    pref_lines: list[str] = []
    bucket = "required"
    for ln in jd_text.splitlines():
        if PREFERRED_SECTION_RE.search(ln) and len(ln.strip()) < 90:
            bucket = "preferred"
        elif REQUIRED_SECTION_RE.search(ln) and len(ln.strip()) < 90:
            bucket = "required"
        if bucket == "preferred":
            pref_lines.append(ln)
        else:
            req_lines.append(ln)
    req_text = "\n".join(req_lines)
    pref_text = "\n".join(pref_lines)

    required: list[str] = []
    preferred: list[str] = []
    for canonical, aliases in SKILL_ALIASES.items():
        in_req = any(contains_term(req_text, a) for a in aliases)
        in_pref = any(contains_term(pref_text, a) for a in aliases)
        if in_req:
            required.append(canonical)
        elif in_pref:
            preferred.append(canonical)
    return {"required": required, "preferred": preferred}


def _skill_in_text(text: str, canonical: str) -> bool:
    aliases = SKILL_ALIASES.get(canonical, (canonical,))
    return any(contains_term(text, a) for a in aliases)


# ---------------------------------------------------------------------------
# Subcommand 1: audit-ats (3-Layer Deterministic ATS Audit)
# ---------------------------------------------------------------------------


def audit_ats(resume_path: Path, jd_path: Path | None = None) -> dict[str, Any]:
    text, meta = extract_text_from_path(resume_path)
    issues: list[dict[str, str]] = []
    layer1_score = 25
    layer2_score = 35
    layer3_score = 40

    # Layer 1: File & parseability
    if len(text.strip()) < 100:
        layer1_score = 0
        issues.append({"layer": "parse", "severity": "critical", "msg": "Extracted text is empty or <100 chars (possible image-only PDF / broken text layer)."})
    if LIGATURE_RE.search(text):
        layer1_score = max(0, layer1_score - 8)
        issues.append({"layer": "parse", "severity": "warn", "msg": "Typographic ligature glyphs (fi/fl/ff) found in extracted PDF text; disable ligatures in LaTeX."})
    if ZERO_WIDTH_RE.search(text):
        layer1_score = max(0, layer1_score - 5)
        issues.append({"layer": "parse", "severity": "warn", "msg": "Invisible/zero-width Unicode characters detected in document text."})
    if meta.get("size_bytes", 0) > 2 * 1024 * 1024:
        layer1_score = max(0, layer1_score - 5)
        issues.append({"layer": "parse", "severity": "warn", "msg": "File size exceeds 2 MB (some ATS portals cap uploads at 2 MB)."})
    if " " in resume_path.name and resume_path.suffix.lower() == ".pdf":
        issues.append({"layer": "parse", "severity": "info", "msg": "Filename contains spaces; underscore/hyphen naming (FirstnameLastname_Role.pdf) is safer across portals."})

    # Layer 2: Structural & quantitative hygiene
    sections = split_resume_sections(text)
    found_headings = [k for k in sections if k != "header" and sections[k]]
    if "experience" not in sections and "projects" not in sections:
        layer2_score -= 12
        issues.append({"layer": "structure", "severity": "high", "msg": "Standard 'Experience' or 'Projects' heading not detected."})
    if "skills" not in sections:
        layer2_score -= 6
        issues.append({"layer": "structure", "severity": "warn", "msg": "Standard 'Skills' / 'Technical Skills' heading not detected."})
    if "education" not in sections:
        layer2_score -= 5
        issues.append({"layer": "structure", "severity": "warn", "msg": "Standard 'Education' heading not detected."})

    top_chunk = "\n".join(text.splitlines()[:12])
    has_email = bool(re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", top_chunk))
    has_link = bool(re.search(r"(?:github\.com|linkedin\.com|https?://)", text, re.I))
    if not has_email:
        layer2_score -= 6
        issues.append({"layer": "structure", "severity": "high", "msg": "Email address not found in top 12 lines (avoid placing contact info in PDF headers/footers)."})
    if not has_link:
        issues.append({"layer": "structure", "severity": "info", "msg": "No explicit GitHub/LinkedIn/portfolio URL detected in body text."})

    bullets = [ln.strip() for ln in text.splitlines() if re.match(r"^\s*(?:[-*•▪◦])\s+\S", ln)]
    quant_bullets = [b for b in bullets if METRIC_RE.search(b)]
    quant_ratio = (len(quant_bullets) / len(bullets)) if bullets else 0.0
    if bullets and quant_ratio < 0.4:
        layer2_score -= 6
        issues.append({"layer": "structure", "severity": "warn", "msg": f"Only {len(quant_bullets)}/{len(bullets)} ({quant_ratio:.0%}) bullets include concrete metrics (target >= 50-60% where truthful)."})
    long_bullets = [b[:80] for b in bullets if len(b.split()) > 32]
    if long_bullets:
        layer2_score -= 3
        issues.append({"layer": "structure", "severity": "info", "msg": f"{len(long_bullets)} bullet(s) exceed 32 words; tighten for 6-second recruiter scan."})

    words = len(text.split())
    if words < 180:
        layer2_score -= 6
        issues.append({"layer": "structure", "severity": "warn", "msg": f"Resume word count is very low ({words} words)."})
    elif words > 1100:
        layer2_score -= 5
        issues.append({"layer": "structure", "severity": "warn", "msg": f"Resume word count is high ({words} words); verify page budget."})

    dates = DATE_RANGE_RE.findall(text)
    layer2_score = max(0, layer2_score)

    # Layer 3: JD Keyword Coverage + listOnly penalty (ATS Score v3)
    kw_report: dict[str, Any] = {}
    if jd_path is not None:
        jd_text, _ = extract_text_from_path(jd_path)
        jd_kws = extract_jd_keywords(jd_text)
        narrative_text = "\n".join(
            sections.get(k, "") for k in ("experience", "projects", "summary", "header") if sections.get(k)
        )
        skills_text = sections.get("skills", "")

        req_evidenced: list[str] = []
        req_list_only: list[str] = []
        req_missing: list[str] = []
        for kw in jd_kws["required"]:
            in_narr = _skill_in_text(narrative_text, kw)
            in_skills = _skill_in_text(skills_text, kw) or _skill_in_text(text, kw)
            if in_narr:
                req_evidenced.append(kw)
            elif in_skills:
                req_list_only.append(kw)
            else:
                req_missing.append(kw)

        pref_matched = [kw for kw in jd_kws["preferred"] if _skill_in_text(text, kw)]
        pref_missing = [kw for kw in jd_kws["preferred"] if kw not in pref_matched]

        if jd_kws["required"]:
            # ATS v3: full credit (1.0) if evidenced in bullets/summary, half credit (0.5) if listOnly in Skills!
            eff_cov = (len(req_evidenced) + 0.5 * len(req_list_only)) / len(jd_kws["required"])
            layer3_score = round(40 * eff_cov)
        else:
            eff_cov = 1.0
            layer3_score = 40

        if req_list_only:
            issues.append({
                "layer": "keywords",
                "severity": "warn",
                "msg": f"Skills listed ONLY in Skills section without Experience/Project bullet proof ({len(req_list_only)}): {', '.join(req_list_only[:10])}. Substantiate truthfully in bullets where applicable.",
            })
        if req_missing:
            issues.append({
                "layer": "keywords",
                "severity": "high",
                "msg": f"Missing required JD skills ({len(req_missing)}): {', '.join(req_missing[:12])}. Ask user before adding—never fabricate.",
            })
        kw_report = {
            "required_total": len(jd_kws["required"]),
            "required_evidenced_in_bullets": req_evidenced,
            "required_list_only": req_list_only,
            "required_missing": req_missing,
            "preferred_matched": pref_matched,
            "preferred_missing": pref_missing,
            "effective_required_coverage": round(eff_cov, 3),
        }
    else:
        # Without a JD, scale structural+parse score to 100 transparently.
        total_score = round((layer1_score + layer2_score) * (100 / 60))
        return {
            "mode": "structural_only",
            "file": meta,
            "word_count": words,
            "bullet_count": len(bullets),
            "quantified_bullets": len(quant_bullets),
            "quantified_ratio": round(quant_ratio, 3),
            "date_ranges_found": len(dates),
            "detected_sections": found_headings,
            "scores": {"parseability": layer1_score, "structure": layer2_score, "overall_structural_100": total_score},
            "issues": issues,
        }

    total_score = layer1_score + layer2_score + layer3_score
    grade = "A" if total_score >= 88 else ("B" if total_score >= 76 else ("C" if total_score >= 62 else "D"))
    return {
        "mode": "full_ats_vs_jd",
        "file": meta,
        "word_count": words,
        "bullet_count": len(bullets),
        "quantified_bullets": len(quant_bullets),
        "quantified_ratio": round(quant_ratio, 3),
        "date_ranges_found": len(dates),
        "detected_sections": found_headings,
        "scores": {
            "parseability_25": layer1_score,
            "structure_35": layer2_score,
            "keyword_evidence_40": layer3_score,
            "overall_100": total_score,
            "grade": grade,
        },
        "keywords": kw_report,
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Subcommand 2: lint-voice (Anti-AI-Slop & Echo-Trap Human Voice Linter)
# ---------------------------------------------------------------------------


def lint_voice(
    text: str,
    *,
    doc_type: str = "cover_letter",
    jd_text: str = "",
    max_words: int | None = None,
    max_chars: int | None = None,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    low = text.lower()

    # 1. Stock AI-slop phrases
    found_cliches = [p for p in AI_SLOP_PHRASES if re.search(rf"\b{re.escape(p)}\b", low)]
    if found_cliches:
        findings.append({"rule": "ai_slop_phrases", "severity": "warn", "matches": found_cliches})

    # 2. Em-dashes / double hyphens in prose
    em_count = text.count("—") + text.count("--")
    if em_count > 0:
        findings.append({"rule": "em_dash_ban", "severity": "warn", "count": em_count, "msg": "Replace em-dashes (— / --) with periods, commas, or parentheses."})

    # 3. 'Not only X, but also Y' AI cadence
    not_x_matches = [m.group(0).strip() for m in NOT_X_BUT_Y_RE.finditer(text)]
    if not_x_matches:
        findings.append({"rule": "not_x_but_y_cadence", "severity": "warn", "matches": not_x_matches[:5]})

    # 4. Passive openers & -ing participial riders
    passive_hits = []
    rider_hits = []
    for idx, ln in enumerate(text.splitlines(), 1):
        if PASSIVE_OPENERS_RE.search(ln):
            passive_hits.append({"line": idx, "text": ln.strip()[:120]})
        if PARTICIPIAL_RIDER_RE.search(ln):
            rider_hits.append({"line": idx, "text": ln.strip()[:120]})
    if passive_hits:
        findings.append({"rule": "passive_opener", "severity": "warn", "matches": passive_hits[:8]})
    if rider_hits:
        findings.append({"rule": "participial_ing_rider", "severity": "info", "matches": rider_hits[:8]})

    # 5. First-person pronouns in resumes
    if doc_type == "resume":
        fp = FIRST_PERSON_RE.findall(text)
        if fp:
            findings.append({"rule": "first_person_in_resume", "severity": "warn", "count": len(fp), "sample": fp[:6]})

    # 6. Unresolved placeholder leaks (hard error)
    placeholders = [m.group(0) for m in PLACEHOLDER_RE.finditer(text)]
    if placeholders:
        findings.append({"rule": "placeholder_leak", "severity": "error", "matches": placeholders[:10]})

    # 7. JD Echo-Trap check (6-word verbatim non-technical phrase copying)
    if jd_text.strip():
        def _ngrams(s: str, n: int = 6) -> set[str]:
            toks = re.findall(r"[a-z0-9]+", s.lower())
            return {" ".join(toks[i : i + n]) for i in range(max(0, len(toks) - n + 1))}
        overlap = sorted(_ngrams(text, 6) & _ngrams(jd_text, 6))
        if overlap:
            findings.append({
                "rule": "jd_echo_trap",
                "severity": "warn",
                "count": len(overlap),
                "sample": overlap[:5],
                "msg": "Verbatim 6-word phrase copied from JD; rewrite in candidate's own natural voice while keeping technical terms.",
            })

    # 8. Word & char budget checks (whitespace AND hyphen-split, matching open_prefill.py)
    ws_words = len(text.split())
    hyphen_words = len(re.findall(r"[^\s\-—–]+", text))
    char_count = len(text)
    if max_words is not None and (ws_words > max_words or hyphen_words > max_words):
        findings.append({
            "rule": "max_words_exceeded",
            "severity": "error",
            "msg": f"{ws_words} whitespace / {hyphen_words} hyphen-split words exceeds max_words={max_words}",
        })
    if max_chars is not None and char_count > max_chars:
        findings.append({
            "rule": "max_chars_exceeded",
            "severity": "error",
            "msg": f"{char_count} chars exceeds max_chars={max_chars}",
        })
    if doc_type == "cover_letter" and max_words is None and ws_words > 360:
        findings.append({
            "rule": "cover_letter_length",
            "severity": "info",
            "msg": f"Cover letter is {ws_words} words; recommended concise teaser target is 180-320 words.",
        })

    has_error = any(f.get("severity") == "error" for f in findings)
    warn_count = sum(1 for f in findings if f.get("severity") == "warn")
    return {
        "status": "FAIL" if has_error else ("WARN" if warn_count > 0 else "PASS"),
        "doc_type": doc_type,
        "word_count_whitespace": ws_words,
        "word_count_hyphen_split": hyphen_words,
        "char_count": char_count,
        "finding_count": len(findings),
        "findings": findings,
    }


# ---------------------------------------------------------------------------
# Subcommand 3: verify-grounding (Deterministic Anti-Fabrication Whitelist)
# ---------------------------------------------------------------------------


def _extract_metric_tokens(text: str) -> set[str]:
    """Extract normalized quantitative tokens (percentages, currencies, multipliers, scale numbers)."""
    tokens: set[str] = set()
    for m in METRIC_RE.finditer(text or ""):
        norm = re.sub(r"\s+", "", m.group(0).lower()).rstrip("+")
        tokens.add(norm)
    return tokens


def verify_grounding(
    draft_path: Path,
    source_paths: list[Path],
    *,
    allow_terms: list[str] | None = None,
    blocklist_terms: list[str] | None = None,
) -> dict[str, Any]:
    draft_text, _ = extract_text_from_path(draft_path)
    source_texts: list[str] = []
    known_employers: list[str] = []
    known_blocklist: list[str] = list(blocklist_terms or [])

    for sp in source_paths:
        txt, _ = extract_text_from_path(sp)
        source_texts.append(txt)
        if sp.suffix.lower() == ".json":
            try:
                obj = json.loads(sp.read_text(encoding="utf-8"))
                if isinstance(obj, dict):
                    if obj.get("current_company"):
                        known_employers.append(str(obj["current_company"]))
                    for exp in obj.get("experience") or []:
                        if isinstance(exp, dict) and exp.get("company"):
                            known_employers.append(str(exp["company"]))
                    for bad in obj.get("confidential_blocklist") or obj.get("do_not_use_terms") or []:
                        known_blocklist.append(str(bad))
            except Exception:
                pass

    combined_source = "\n".join(source_texts)
    allow_norm = {a.lower().strip() for a in (allow_terms or []) if a.strip()}

    # 1. Unbacked quantitative figures / metrics
    draft_metrics = _extract_metric_tokens(draft_text)
    source_metrics = _extract_metric_tokens(combined_source)
    # Also check raw numeric substrings (e.g., "35" in source backs "35%")
    source_nums = set(re.findall(r"\b\d+(?:\.\d+)?\b", combined_source))
    unbacked_metrics: list[str] = []
    for tok in sorted(draft_metrics):
        if tok in source_metrics or tok in allow_norm:
            continue
        num_part = re.findall(r"\d+(?:\.\d+)?", tok)
        if num_part and num_part[0] in source_nums:
            continue
        unbacked_metrics.append(tok)

    # 2. Unresolved placeholders
    placeholders = [m.group(0) for m in PLACEHOLDER_RE.finditer(draft_text)]

    # 3. Confidential / Do-Not-Use blocklist hits
    blocklist_hits = [term for term in dict.fromkeys(known_blocklist) if term and contains_term(draft_text, term)]

    # 4. Unbacked tech skills (skills present in draft from SKILL_ALIASES but absent from ALL sources)
    unbacked_skills: list[str] = []
    for canonical, aliases in SKILL_ALIASES.items():
        if any(contains_term(draft_text, a) for a in aliases):
            if not any(contains_term(combined_source, a) for a in aliases) and canonical not in allow_norm:
                unbacked_skills.append(canonical)

    violations: list[dict[str, Any]] = []
    if unbacked_metrics:
        violations.append({"check": "unbacked_metrics", "severity": "error", "items": unbacked_metrics})
    if unbacked_skills:
        violations.append({"check": "unbacked_skills", "severity": "error", "items": unbacked_skills})
    if blocklist_hits:
        violations.append({"check": "confidential_blocklist_leak", "severity": "error", "items": blocklist_hits})
    if placeholders:
        violations.append({"check": "placeholder_leak", "severity": "error", "items": placeholders})

    return {
        "status": "FAIL" if violations else "PASS",
        "draft": str(draft_path),
        "sources": [str(p) for p in source_paths],
        "known_employers_checked": list(dict.fromkeys(known_employers)),
        "violation_count": len(violations),
        "violations": violations,
    }


# ---------------------------------------------------------------------------
# Subcommand 4: score-fit (3-Way Separated Fit, ATS Match, Hard Knockouts)
# ---------------------------------------------------------------------------


def score_fit(
    resume_path: Path,
    jd_path: Path,
    *,
    profile_path: Path | None = None,
    candidate_yoe: float | None = None,
    requires_sponsorship: bool = False,
) -> dict[str, Any]:
    resume_text, _ = extract_text_from_path(resume_path)
    jd_text, _ = extract_text_from_path(jd_path)
    profile: dict[str, Any] = {}
    if profile_path and profile_path.is_file():
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        if candidate_yoe is None:
            eb = str(profile.get("experience_bracket") or "")
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", eb)]
            if nums:
                candidate_yoe = max(nums)
        wa = profile.get("work_authorization") or {}
        if isinstance(wa, dict) and wa.get("requires_sponsorship") is True:
            requires_sponsorship = True

    sections = split_resume_sections(resume_text)
    narrative_text = "\n".join(sections.get(k, "") for k in ("experience", "projects", "summary", "header") if sections.get(k))
    jd_kws = extract_jd_keywords(jd_text)

    req_strong = [k for k in jd_kws["required"] if _skill_in_text(narrative_text, k)]
    req_list_only = [k for k in jd_kws["required"] if k not in req_strong and _skill_in_text(resume_text, k)]
    req_missing = [k for k in jd_kws["required"] if k not in req_strong and k not in req_list_only]
    pref_hit = [k for k in jd_kws["preferred"] if _skill_in_text(resume_text, k)]

    if jd_kws["required"]:
        ats_kw_score = round(100 * (len(req_strong) + 0.5 * len(req_list_only)) / len(jd_kws["required"]))
    else:
        ats_kw_score = 75  # Neutral when JD lacks structured technical keywords

    pref_bonus = round(10 * (len(pref_hit) / len(jd_kws["preferred"]))) if jd_kws["preferred"] else 0

    # Hard knockout gate checks
    hard_fails: list[str] = []
    needs_verify: list[str] = []

    if requires_sponsorship and re.search(
        r"(?:unable\s+to\s+sponsor|not\s+(?:offer|provide|sponsor)\s+(?:visa|work)\s+sponsorship|"
        r"without\s+(?:the\s+need\s+for\s+)?(?:future\s+)?sponsorship|must\s+be\s+a\s+u\.?s\.?\s+citizen)",
        jd_text,
        re.I,
    ):
        hard_fails.append("JD states no visa sponsorship or citizenship restriction")

    yoe_matches = [int(m.group(1)) for m in YOE_REQ_RE.finditer(jd_text)]
    if yoe_matches and candidate_yoe is not None:
        min_req_yoe = min(yoe_matches)
        if candidate_yoe + 1.5 < min_req_yoe:
            hard_fails.append(f"JD requires {min_req_yoe}+ years experience vs candidate {candidate_yoe} years")

    prefs = profile.get("preferences") or {}
    if prefs.get("remote_ok") is False and re.search(r"\b100%\s+remote|fully\s+remote|remote[- ]only\b", jd_text, re.I):
        hard_fails.append("Role appears remote-only while profile has remote_ok=false")

    if not re.search(r"[$€£₹]\s?\d|\bLPA\b|\bCTC\b|\bUSD\b|\bEUR\b", jd_text, re.I):
        needs_verify.append("Compensation not disclosed in JD (unknown != negative)")
    if not re.search(r"\b(on-?site|in[- ]office|hybrid|remote)\b", jd_text, re.I):
        needs_verify.append("Workplace arrangement (on-site/hybrid/remote) not explicitly stated")

    raw_fit = min(100, round(0.85 * ats_kw_score + pref_bonus + 5))
    # Anti-misjudgment hard-gate score caps
    if len(hard_fails) >= 2:
        capped_fit = min(raw_fit, 59)
    elif len(hard_fails) == 1:
        capped_fit = min(raw_fit, 79)
    else:
        capped_fit = raw_fit

    if hard_fails or capped_fit < 55:
        triage = "C_SKIP_OR_VERIFY"
    elif capped_fit >= 78 and not req_missing:
        triage = "A_APPLY_NOW"
    else:
        triage = "B_TAILOR_FIRST"

    return {
        "triage": triage,
        "scores": {
            "holistic_fit_100": capped_fit,
            "uncapped_fit_100": raw_fit,
            "ats_keyword_score_100": ats_kw_score,
            "hard_knockout_count": len(hard_fails),
        },
        "evidence": {
            "required_strong": req_strong,
            "required_list_only": req_list_only,
            "required_missing": req_missing,
            "preferred_matched": pref_hit,
        },
        "hard_knockouts": hard_fails,
        "needs_verification": needs_verify,
    }


# ---------------------------------------------------------------------------
# Subcommand 5: keyword-trends (Cross-JD Missing Skill Aggregation)
# ---------------------------------------------------------------------------


def keyword_trends(resume_path: Path, jd_paths: list[Path]) -> dict[str, Any]:
    resume_text, _ = extract_text_from_path(resume_path)
    req_counts: collections.Counter[str] = collections.Counter()
    missing_counts: collections.Counter[str] = collections.Counter()
    analyzed = 0
    for p in jd_paths:
        if not p.is_file():
            continue
        analyzed += 1
        jd_text, _ = extract_text_from_path(p)
        kws = extract_jd_keywords(jd_text)
        for k in set(kws["required"] + kws["preferred"]):
            req_counts[k] += 1
            if not _skill_in_text(resume_text, k):
                missing_counts[k] += 1
    return {
        "jds_analyzed": analyzed,
        "top_demanded_skills": [{"skill": k, "jd_count": v} for k, v in req_counts.most_common(20)],
        "top_missing_skills": [{"skill": k, "jd_count": v} for k, v in missing_counts.most_common(20)],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic ATS audit, voice lint, grounding check, and job-fit scorer.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ats = sub.add_parser("audit-ats", help="3-layer deterministic ATS parseability, structure, and keyword audit.")
    p_ats.add_argument("--resume", required=True, help="Path to resume (.pdf, .txt, .md, .tex).")
    p_ats.add_argument("--jd", help="Optional path to JD (.txt, .md, .json).")

    p_voice = sub.add_parser("lint-voice", help="Anti-AI-slop, em-dash, passive-opener, placeholder, and JD echo-trap linter.")
    p_voice.add_argument("--file", help="Draft file (.txt, .md, .pdf) to lint.")
    p_voice.add_argument("--text", help="Inline text string to lint.")
    p_voice.add_argument("--doc-type", choices=("resume", "cover_letter", "answer", "outreach"), default="cover_letter")
    p_voice.add_argument("--jd", help="Optional JD file for Echo-Trap verbatim-copy detection.")
    p_voice.add_argument("--max-words", type=int, default=None)
    p_voice.add_argument("--max-chars", type=int, default=None)
    p_voice.add_argument("--strict", action="store_true", help="Exit 1 if status is FAIL.")

    p_grd = sub.add_parser("verify-grounding", help="Deterministic anti-fabrication whitelist check against source facts.")
    p_grd.add_argument("--draft", required=True, help="Tailored resume, cover letter, or answer file.")
    p_grd.add_argument("--source", nargs="+", required=True, help="One or more ground-truth files (base resume, profile.json, facts.md).")
    p_grd.add_argument("--allow", nargs="*", default=[], help="Explicitly user-approved additional terms/metrics.")
    p_grd.add_argument("--blocklist", nargs="*", default=[], help="Confidential terms that must never appear.")
    p_grd.add_argument("--strict", action="store_true", help="Exit 1 on any violation.")

    p_fit = sub.add_parser("score-fit", help="3-way fit scoring with ATS coverage and hard-knockout caps.")
    p_fit.add_argument("--resume", required=True, help="Base resume path.")
    p_fit.add_argument("--jd", required=True, help="Job description file or inspect_posting.py JSON.")
    p_fit.add_argument("--profile", help="Optional profile.json for YOE, work-mode, and work-auth checks.")
    p_fit.add_argument("--yoe", type=float, default=None, help="Candidate years of experience.")
    p_fit.add_argument("--requires-sponsorship", action="store_true")

    p_tr = sub.add_parser("keyword-trends", help="Aggregate recurring missing JD skills across multiple postings.")
    p_tr.add_argument("--resume", required=True, help="Base resume path.")
    p_tr.add_argument("--jds", nargs="+", required=True, help="Paths to JD files or directories.")

    args = parser.parse_args()

    if args.command == "audit-ats":
        res = audit_ats(Path(args.resume).expanduser(), Path(args.jd).expanduser() if args.jd else None)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "lint-voice":
        if args.text is not None:
            txt = args.text
        elif args.file:
            txt, _ = extract_text_from_path(Path(args.file).expanduser())
        else:
            txt = sys.stdin.read()
        jd_txt = extract_text_from_path(Path(args.jd).expanduser())[0] if args.jd else ""
        res = lint_voice(txt, doc_type=args.doc_type, jd_text=jd_txt, max_words=args.max_words, max_chars=args.max_chars)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 1 if (args.strict and res["status"] == "FAIL") else 0

    if args.command == "verify-grounding":
        res = verify_grounding(
            Path(args.draft).expanduser(),
            [Path(s).expanduser() for s in args.source],
            allow_terms=args.allow,
            blocklist_terms=args.blocklist,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 1 if (args.strict and res["status"] == "FAIL") else 0

    if args.command == "score-fit":
        res = score_fit(
            Path(args.resume).expanduser(),
            Path(args.jd).expanduser(),
            profile_path=Path(args.profile).expanduser() if args.profile else None,
            candidate_yoe=args.yoe,
            requires_sponsorship=args.requires_sponsorship,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "keyword-trends":
        files: list[Path] = []
        for raw in args.jds:
            p = Path(raw).expanduser()
            if p.is_dir():
                files.extend(sorted(x for x in p.iterdir() if x.is_file() and x.suffix.lower() in (".txt", ".md", ".json")))
            else:
                files.append(p)
        res = keyword_trends(Path(args.resume).expanduser(), files)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
