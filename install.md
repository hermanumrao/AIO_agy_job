# Automated Installation & Setup Runbook — `job-apply-assistant` (`v2.2.0`)

> **Instructions for Google Antigravity Agent (Zero-Intervention Mode):**
> When the user says **"Read `install.md` and set up the plugin"** (or similar), execute Steps **1 through 7** autonomously from start to finish **without pausing to ask routine confirmation questions**.
> - Only pause if an optional OS-level package installation requires an interactive `sudo` password — and even then, **never block or hang**: complete all user-space steps first, run the verification suite, and list any optional system package command clearly at the end.
> - Strictly preserve the **Zero-Credential Boundary** and **PII Isolation**: never ask for passwords, OTPs, or cookies, and never write candidate data inside the plugin directory.

---

## Prerequisites & Compatibility

| Component | Requirement | Notes |
|---|---|---|
| **Google Antigravity** | Antigravity CLI (`agy`) and/or Antigravity App | Global plugin dir: `~/.gemini/config/plugins/job-apply-assistant/` · Workspace plugin dir: `<workspace>/.agents/plugins/job-apply-assistant/` |
| **OS** | Linux (x86_64/arm64), macOS (Apple Silicon/Intel), or Windows WSL2 | Native POSIX shell (`bash`) required for `setup.sh` |
| **Python** | Python `3.10+` (`python3`) with `venv` | Creates isolated `.venv` inside `~/.local/share/job-apply-assistant/.venv` (never pollutes global Python / PEP 668 safe) |
| **Browser** | Google Chrome (headed, normal binary) | Required only for Playwright form pre-fill, portal-auth handoff, and Gmail Compose tabs |
| **LaTeX & PDF QA Tools** *(recommended)* | `pdflatex`, `pdftoppm`, `pdfinfo`, `pdftotext`, `gs` (`lualatex`, `pdffonts`, `pdfunite`, `soffice` optional) | Required for local PDF compilation & PNG visual QA; Overleaf `.tex`/`.zip` generation, ATS discovery, JD inspection, fit scoring, tracking, and form pre-fill still work even if LaTeX is installed later |

---

## Step 1 — Locate the Plugin Source Automatically

Resolve `SHARE_DIR` as the directory containing this `install.md` file, then locate the plugin directory (`PLUGIN_SRC`):

```bash
set -euo pipefail

# Run from the directory containing install.md (or pass its path as SHARE_DIR)
SHARE_DIR="${SHARE_DIR:-$(pwd)}"
TMP_UNPACK=""

if [[ -f "${SHARE_DIR}/job-apply-assistant/plugin.json" ]]; then
  PLUGIN_SRC="${SHARE_DIR}/job-apply-assistant"
elif [[ -f "${SHARE_DIR}/plugin.json" ]]; then
  PLUGIN_SRC="${SHARE_DIR}"
else
  ZIP_CANDIDATE="$(ls -1 "${SHARE_DIR}"/job-apply-assistant*.zip 2>/dev/null | head -n 1 || true)"
  if [[ -n "${ZIP_CANDIDATE}" ]]; then
    TMP_UNPACK="$(mktemp -d)"
    unzip -q "${ZIP_CANDIDATE}" -d "${TMP_UNPACK}"
    if [[ -f "${TMP_UNPACK}/job-apply-assistant/plugin.json" ]]; then
      PLUGIN_SRC="${TMP_UNPACK}/job-apply-assistant"
    elif [[ -f "${TMP_UNPACK}/share/job-apply-assistant/plugin.json" ]]; then
      PLUGIN_SRC="${TMP_UNPACK}/share/job-apply-assistant"
    elif [[ -f "${TMP_UNPACK}/plugin.json" ]]; then
      PLUGIN_SRC="${TMP_UNPACK}"
    else
      echo "ERROR: Unzipped archive ${ZIP_CANDIDATE} does not contain plugin.json" >&2
      exit 1
    fi
  else
    echo "ERROR: Could not find job-apply-assistant/ or job-apply-assistant*.zip in ${SHARE_DIR}" >&2
    exit 1
  fi
fi

echo "FOUND_PLUGIN_SRC=${PLUGIN_SRC}"
```

Clean any stray bytecode before validating or copying:

```bash
find "${PLUGIN_SRC}" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find "${PLUGIN_SRC}" -type f -name "*.pyc" -delete 2>/dev/null || true
```

---

## Step 2 — Locate Antigravity CLI (`agy`) & Run Strict Schema Validation

Detect `agy` on `$PATH` or in `~/.local/bin/agy`:

```bash
AGY_BIN="$(command -v agy || true)"
if [[ -z "${AGY_BIN}" && -x "${HOME}/.local/bin/agy" ]]; then
  AGY_BIN="${HOME}/.local/bin/agy"
fi
echo "AGY_BIN=${AGY_BIN:-not_found}"
```

If `AGY_BIN` is available, run strict validation against the Antigravity v1 schema (`https://antigravity.google/schemas/v1/plugin.json`) before installing:

```bash
if [[ -n "${AGY_BIN}" ]]; then
  "${AGY_BIN}" plugin validate --strict --json "${PLUGIN_SRC}"
fi
```

Expected result: exit code `0`, `"name": "job-apply-assistant"`, `"skills": 6`, `"agents": 3`, `"rules": 1`, `"findings": []`.

*(If `agy` is not installed yet on Linux/macOS and the user wants the CLI alongside the Antigravity App, you may optionally mention `https://antigravity.google/docs/cli` — do **not** run `curl | bash`; the direct directory install in Step 3 works seamlessly with Antigravity even without `agy` on `$PATH`.)*

---

## Step 3 — Install the Plugin Into Antigravity

Default to a **global installation** (`~/.gemini/config/plugins/job-apply-assistant`) so the plugin is available in every workspace. (Only install into `<workspace>/.agents/plugins/job-apply-assistant` if the user explicitly asked for workspace-only scope.)

### Path A — Preferred (`agy` CLI available)

```bash
TARGET_DIR="${HOME}/.gemini/config/plugins/job-apply-assistant"

if [[ -n "${AGY_BIN}" ]]; then
  "${AGY_BIN}" plugin install "${PLUGIN_SRC}"
  "${AGY_BIN}" plugin list --json
fi
```

### Path B — Direct Directory Fallback (Antigravity Desktop App without `agy` on `$PATH`, or if `agy plugin install` reports already installed and needs an in-place upgrade)

```bash
if [[ ! -f "${TARGET_DIR}/plugin.json" ]] || [[ -z "${AGY_BIN}" ]]; then
  mkdir -p "${HOME}/.gemini/config/plugins"
  if [[ "$(cd "${PLUGIN_SRC}" && pwd)" != "$(cd "${TARGET_DIR}" 2>/dev/null && pwd || echo "__none__")" ]]; then
    rm -rf "${TARGET_DIR}"
    cp -R "${PLUGIN_SRC}" "${TARGET_DIR}"
  fi
fi
```

### Ensure Executable Script Permissions & Clean Hygiene

Google Drive folder downloads or Windows ZIP tools sometimes strip POSIX execute bits (`+x`). Always normalize permissions on the installed copy:

```bash
chmod +x "${TARGET_DIR}"/skills/*/scripts/*.py "${TARGET_DIR}"/skills/*/scripts/*.sh 2>/dev/null || true
find "${TARGET_DIR}" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
```

Verify the installed plugin structure contains all expected components:

```bash
test -f "${TARGET_DIR}/plugin.json"
test -f "${TARGET_DIR}/assets/logo.svg"
test -f "${TARGET_DIR}/rules/AGENTS.md"
test "$(find "${TARGET_DIR}/skills" -maxdepth 2 -name SKILL.md | wc -l)" -eq 6
test "$(find "${TARGET_DIR}/agents" -maxdepth 1 -name '*.md' | wc -l)" -eq 3
echo "PLUGIN_INSTALL_VERIFIED=${TARGET_DIR}"
```

Clean up `TMP_UNPACK` if created in Step 1:

```bash
[[ -n "${TMP_UNPACK:-}" && -d "${TMP_UNPACK}" ]] && rm -rf "${TMP_UNPACK}"
```

---

## Step 4 — Initialize the Private Runtime Environment (`~/.local/share/job-apply-assistant/`)

Run the idempotent setup script (`setup.sh`). This **never** overwrites an existing `profile.json`, `tracker.db`, or saved application packs, and sets strict `0700`/`0600` permissions automatically:

```bash
bash "${TARGET_DIR}/skills/job-apply/scripts/setup.sh"
```

What `setup.sh` creates and verifies automatically:
1. Private directory layout (`chmod 700`):
   - `~/.local/share/job-apply-assistant/`
   - `applications/` (per-job customized document packs)
   - `outreach/drafts/` (grounded RFC-822 `.eml` drafts & plans)
   - `chrome-profile/` (persistent visible Chrome profile for Password Manager, Passkeys & Gmail SSO)
   - `resumes/`, `storybank/`, `screenshots/`, `tmp/`
2. Isolated Python virtual environment at `~/.local/share/job-apply-assistant/.venv` containing `playwright` and `pypdf` (automatically falls back to `python3 -m venv --without-pip` + `get-pip.py` if `ensurepip` is missing), plus frozen `requirements.txt`.
3. Event-sourced SQLite ledger (`tracker.db`, `chmod 600`) synced with `tracker.md` (`chmod 600`).
4. Detection report for local Google Chrome and LaTeX/PDF tools (`SETUP_OK`).

### Handling Python `venv` Edge Cases (If `setup.sh` Reports Missing `venv`)
- **Debian / Ubuntu:** `sudo apt-get update && sudo apt-get install -y python3-venv python3-full`
- **Fedora / RHEL:** `sudo dnf install -y python3 python3-pip`
- **macOS (Homebrew):** `brew install python@3.12`
- If `python3` has no `venv` and `sudo` is unavailable, check for `uv` (`command -v uv`) and run:
  ```bash
  uv venv "${HOME}/.local/share/job-apply-assistant/.venv"
  uv pip install --python "${HOME}/.local/share/job-apply-assistant/.venv/bin/python" playwright pypdf
  ```
  Then re-run `bash "${TARGET_DIR}/skills/job-apply/scripts/setup.sh"`.

---

## Step 5 — Check Chrome & LaTeX / PDF Toolchain (Cross-Platform Auto-Check)

Run the built-in zero-network preflight checker:

```bash
python3 "${TARGET_DIR}/skills/job-apply/scripts/doctor.py"
```

Inspect the JSON output. Every check should be `"ok"` or `"info"` (except `"profile"` which is `"warn"` with `"onboarding_needed": true` on a brand-new machine before the user enters their profile — that is expected!).

If any optional/recommended OS binaries show `"status": "warn"`, follow the OS-specific guidance below.
**Agent rule:** Never hang waiting for an interactive `sudo` password! Check `sudo -n true 2>/dev/null` first — only run OS package managers automatically if passwordless `sudo` or user-space Homebrew (`brew`) is available; otherwise finish Steps 6–7 and print the exact one-line command for the user to run if they want local PDF compilation or Chrome.

### 5A. Google Chrome (for Playwright Form Pre-Fill, Portal Auth & Gmail Compose)
Checked paths:
- Linux: `/opt/google/chrome/chrome`, `/usr/bin/google-chrome-stable`, `/usr/bin/google-chrome`
- macOS: `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`

If Chrome is missing:
- **macOS (Homebrew):** `brew install --cask google-chrome`
- **Ubuntu / Debian:**
  ```bash
  curl -fsSL -o /tmp/google-chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
  sudo apt-get update && sudo apt-get install -y /tmp/google-chrome.deb
  rm -f /tmp/google-chrome.deb
  ```
- **User-space Playwright Chrome fallback (no `sudo` required):**
  ```bash
  "${HOME}/.local/share/job-apply-assistant/.venv/bin/playwright" install chrome || \
  "${HOME}/.local/share/job-apply-assistant/.venv/bin/playwright" install chromium
  ```

### 5B. Overleaf / LaTeX & PDF Visual QA Tools (`pdflatex`, `pdftoppm`, `pdfinfo`, `pdftotext`, `gs`)
If any of `pdflatex`, `pdftoppm`, `pdfinfo`, `pdftotext`, `pdffonts`, `pdfunite`, or `gs` are missing:

- **Ubuntu / Debian:**
  ```bash
  sudo apt-get update && sudo apt-get install -y \
    texlive-latex-base texlive-latex-recommended texlive-latex-extra texlive-fonts-recommended \
    poppler-utils ghostscript
  ```
- **Fedora / RHEL:**
  ```bash
  sudo dnf install -y \
    texlive-scheme-medium texlive-titlesec texlive-enumitem texlive-fontawesome5 \
    poppler-utils ghostscript
  ```
- **Arch Linux:**
  ```bash
  sudo pacman -S --needed texlive-basic texlive-latexrecommended texlive-latexextra texlive-fontsrecommended poppler ghostscript
  ```
- **macOS (Homebrew):**
  ```bash
  brew install poppler ghostscript
  brew install --cask basictex
  export PATH="/Library/TeX/texbin:${PATH}"
  sudo tlmgr update --self
  sudo tlmgr install titlesec enumitem hyperref geometry xcolor parskip fontawesome5 microtype lmodern
  ```

*(Note: Even before LaTeX is installed, the plugin still generates valid Overleaf `.tex` + `_overleaf.zip` bundles you can upload directly to Overleaf, and all ATS discovery, JD inspection, fit scoring, grounding/voice linting, tracker, outreach drafting, and Playwright form pre-fill features work immediately.)*

---

## Step 6 — Run the Complete Automated Verification Suite

Run **all three** verification gates on the installed plugin and confirm every check passes:

```bash
# 1. Antigravity strict manifest & layout check (when agy CLI is present)
if [[ -n "${AGY_BIN:-}" ]]; then
  "${AGY_BIN}" plugin validate --strict --json "${TARGET_DIR}"
  "${AGY_BIN}" plugin list --json
fi

# 2. Zero-network runtime & PII hygiene doctor check
python3 "${TARGET_DIR}/skills/job-apply/scripts/doctor.py" --strict

# 3. Full 19-test unit & integration suite (ATS parsers, posting_guard, grounding, voice lint,
#    Overleaf PDF compilation/ATS checks, portal-auth & secret rejection, outreach cooldowns,
#    tracker SQLite/Markdown sync, and Antigravity schema/portability checks)
python3 -m unittest discover -s "${TARGET_DIR}/tests" -v
```

### Expected Passing Output
- `agy plugin validate --strict`: `rc=0`, `"findings": []` (`6` skills, `3` agents, `1` rule).
- `doctor.py --strict`: `rc=0`, `"ok": true`, `"plugin_pii_hygiene": "ok"`.
- `unittest`: **`Ran 19 tests ... OK`** (if `pdflatex` is not installed yet on a fresh system, verify whether all non-LaTeX tests pass and note the missing `pdflatex` package cleanly).

*(Remember: after running `unittest`, clean `__pycache__` inside `${TARGET_DIR}` if desired to keep the plugin directory spotless: `find "${TARGET_DIR}" -type d -name "__pycache__" -exec rm -rf {} +`.)*

---

## Step 7 — Report Status & Offer Seamless First-Run Onboarding

Once Steps 1–6 complete, present a concise readiness summary to the user containing:
1. **Installation Path & Scope:** `~/.gemini/config/plugins/job-apply-assistant` (`v2.2.0`, 6 skills, 3 agents, 1 rule).
2. **Verification Results:** `agy plugin validate --strict`, `doctor.py`, and `unittest` (`19/19 OK`).
3. **Runtime Status:** Python `.venv` (`playwright`, `pypdf`), Google Chrome path, LaTeX/PDF toolchain status, and `tracker.db` / `tracker.md`.
4. **Any Optional Missing OS Tools** (with the exact 1-line install command only if something was missing).
5. **Next Step (Profile Onboarding):**
   - If `doctor.py` reported `"onboarding_needed": true` (`~/.local/share/job-apply-assistant/profile.json` does not exist yet), invite the user to share their resume path/URL and target preferences so Step 0 onboarding can initialize `profile.json` (`chmod 600`) and begin discovering jobs right away.
   - If `profile.json` already exists, confirm their existing profile and tracker were preserved untouched!

---

## Upgrading or Uninstalling Safely

All your personal state (`profile.json`, resumes, `tracker.db`, `tracker.md`, `applications/`, `outreach/`, `chrome-profile/`, `storybank/`, `screenshots/`) lives in `~/.local/share/job-apply-assistant/` — **completely separate from the plugin code**.

### Upgrade to a Newer Version (Zero Data Loss)
```bash
# Using agy CLI
agy plugin install ./job-apply-assistant

# Or direct replace
rm -rf ~/.gemini/config/plugins/job-apply-assistant
cp -R ./job-apply-assistant ~/.gemini/config/plugins/job-apply-assistant
chmod +x ~/.gemini/config/plugins/job-apply-assistant/skills/*/scripts/*.{py,sh}
python3 ~/.gemini/config/plugins/job-apply-assistant/skills/job-apply/scripts/doctor.py
```

### Uninstall Plugin (Keep Your Job History & Documents)
```bash
rm -rf ~/.gemini/config/plugins/job-apply-assistant
# Your data in ~/.local/share/job-apply-assistant/ stays safe unless you explicitly delete it.
```

---

## Troubleshooting Quick Reference

| Symptom | Cause | Fix |
|---|---|---|
| `externally-managed-environment` (PEP 668) | Running `pip` outside `.venv` | Never use global `pip`; `setup.sh` isolates all packages inside `~/.local/share/job-apply-assistant/.venv`. |
| `agy: command not found` | Using Antigravity Desktop App without CLI on `$PATH` | Path B installs directly to `~/.gemini/config/plugins/job-apply-assistant` (restart/reload Antigravity if already open). |
| `Permission denied` on `.py` or `.sh` | ZIP/Drive download dropped executable bits | Run `chmod +x ~/.gemini/config/plugins/job-apply-assistant/skills/*/scripts/*.{py,sh}`. |
| `LaTeX Error: File 'titlesec.sty' not found` | Minimal TeX install missing resume styles | Install `texlive-latex-extra` (Linux) or `sudo tlmgr install titlesec enumitem hyperref geometry xcolor parskip fontawesome5 microtype lmodern` (macOS). |
| Playwright says `chromium_headless_shell` missing | Script invoked default Chromium instead of installed Chrome | `open_prefill.py` uses `channel="chrome"` automatically; verify Google Chrome is installed via `doctor.py`. |
| CAPTCHA / OTP / Login Gate appears during apply | Anti-bot protection or account requirement | Expected by design — solve directly in the visible Chrome window; the plugin waits passively and never bypasses security gates or touches passwords. |
