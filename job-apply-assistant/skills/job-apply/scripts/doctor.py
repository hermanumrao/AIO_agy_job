#!/usr/bin/env python3
"""Preflight runtime, toolchain, profile, permissions, and PII hygiene checker."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any


PLUGIN_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_STATE_DIR = Path.home() / ".local" / "share" / "job-apply-assistant"

CHROME_CANDIDATES = (
    "/opt/google/chrome/chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/google-chrome",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)


def check_item(name: str, status: str, detail: str, fix: str = "") -> dict[str, str]:
    entry = {"name": name, "status": status, "detail": detail}
    if fix:
        entry["fix"] = fix
    return entry


def check_file_mode_private(path: Path) -> bool:
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
        return (mode & 0o077) == 0
    except OSError:
        return False


def probe_venv_pkg(venv_py: Path, pkg: str) -> str | None:
    if not venv_py.is_file():
        return None
    try:
        res = subprocess.run(
            [str(venv_py), "-c", f"import importlib.metadata; print(importlib.metadata.version('{pkg}'))"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return None


def run_doctor(state_dir: Path) -> dict[str, Any]:
    checks: list[dict[str, str]] = []
    checks.append(check_item("python", "ok", f"{sys.version.split()[0]} ({sys.executable})"))

    # State dir & onboarding
    onboarding_needed = False
    if state_dir.is_dir():
        priv = check_file_mode_private(state_dir)
        checks.append(check_item(
            "state_dir",
            "ok" if priv else "warn",
            f"{state_dir} (private={priv})",
            "" if priv else f"chmod 700 {state_dir}",
        ))
    else:
        onboarding_needed = True
        checks.append(check_item(
            "state_dir", "warn", f"{state_dir} does not exist yet",
            "Run setup.sh --resume <path-or-url> to initialize runtime",
        ))

    profile_path = state_dir / "profile.json"
    if profile_path.is_file():
        priv = check_file_mode_private(profile_path)
        try:
            prof = json.loads(profile_path.read_text(encoding="utf-8"))
            missing = [k for k in ("first_name", "last_name", "email") if not prof.get(k)]
            if missing:
                checks.append(check_item(
                    "profile", "warn", f"Missing fields: {', '.join(missing)}; chmod600={priv}",
                    "Complete profile fields during Step 0 onboarding",
                ))
            elif not priv:
                checks.append(check_item(
                    "profile", "warn", "profile.json is readable by group/others",
                    f"chmod 600 {profile_path}",
                ))
            else:
                checks.append(check_item("profile", "ok", f"Loaded and private ({profile_path})"))
        except Exception as exc:
            checks.append(check_item("profile", "error", f"Invalid JSON: {exc}", "Fix or recreate profile.json"))
    else:
        onboarding_needed = True
        checks.append(check_item(
            "profile", "warn", "profile.json not found",
            "Collect candidate profile in Step 0 before discovering or applying",
        ))

    # Venv packages
    venv_py = state_dir / ".venv" / "bin" / "python"
    pw_ver = probe_venv_pkg(venv_py, "playwright")
    checks.append(check_item(
        "playwright_venv",
        "ok" if pw_ver else "warn",
        f"playwright {pw_ver}" if pw_ver else "Not installed in state .venv (needed only for live browser pre-fill)",
        "" if pw_ver else "Run setup.sh to install Playwright in ~/.local/share/job-apply-assistant/.venv",
    ))
    pypdf_ver = probe_venv_pkg(venv_py, "pypdf")
    checks.append(check_item(
        "pypdf_venv",
        "ok" if pypdf_ver else "info",
        f"pypdf {pypdf_ver}" if pypdf_ver else "Not in .venv (Poppler/Ghostscript CLI fallbacks work)",
    ))

    # Local Chrome
    chrome = next((c for c in CHROME_CANDIDATES if os.access(c, os.X_OK)), shutil.which("google-chrome") or "")
    checks.append(check_item(
        "chrome",
        "ok" if chrome else "warn",
        chrome or "Google Chrome not found",
        "" if chrome else "Install Google Chrome for headed Playwright form pre-fill",
    ))

    # LaTeX & PDF toolchain
    for binary, required_for in (
        ("pdflatex", "Overleaf/LaTeX PDF compilation"),
        ("pdftoppm", "Mandatory PNG visual QA of compiled PDFs"),
        ("pdfinfo", "PDF page count & metadata checks"),
        ("pdftotext", "Deterministic ATS text-layer extraction audit"),
        ("gs", "PDF compression & rendering"),
    ):
        found = shutil.which(binary)
        checks.append(check_item(
            f"tool:{binary}",
            "ok" if found else "warn",
            found or f"missing ({required_for})",
            "" if found else f"Install {binary} for {required_for}",
        ))
    for opt_bin in ("lualatex", "pdffonts", "pdfunite", "soffice"):
        found = shutil.which(opt_bin)
        checks.append(check_item(f"tool:{opt_bin}", "ok" if found else "info", found or "optional; not installed"))

    # Tracker presence
    db_path = state_dir / "tracker.db"
    md_path = state_dir / "tracker.md"
    if db_path.is_file() or md_path.is_file():
        checks.append(check_item(
            "tracker", "ok",
            f"db={'yes' if db_path.is_file() else 'no'}, md={'yes' if md_path.is_file() else 'no'}",
        ))
    else:
        checks.append(check_item(
            "tracker", "info", "No tracker initialized yet",
            "Run tracker_cli.py init or setup.sh",
        ))

    # Plugin hygiene: ensure no personal profile/resume leaked inside plugin directory
    leaked = []
    for bad_name in ("profile.json", "tracker.db", "tracker.md", "seen_jobs.json"):
        if (PLUGIN_ROOT / bad_name).exists():
            leaked.append(bad_name)
    checks.append(check_item(
        "plugin_pii_hygiene",
        "error" if leaked else "ok",
        f"Unexpected user state files in plugin dir: {leaked}" if leaked else "Plugin directory clean (zero user state files)",
        f"Move {leaked} to {state_dir}" if leaked else "",
    ))

    has_error = any(c["status"] == "error" for c in checks)
    return {
        "ok": not has_error,
        "onboarding_needed": onboarding_needed,
        "plugin_root": str(PLUGIN_ROOT),
        "state_dir": str(state_dir),
        "checks": checks,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run preflight health checks for job-apply-assistant.")
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR), help="Candidate state directory.")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any error check fails.")
    args = parser.parse_args()

    report = run_doctor(Path(args.state_dir).expanduser())
    print(json.dumps(report, indent=2))
    if args.strict and not report["ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
