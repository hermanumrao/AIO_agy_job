#!/usr/bin/env bash
set -euo pipefail

STATE_DIR="${HOME}/.local/share/job-apply-assistant"
RESUME_SOURCE=""
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
TRACKER_CLI="${PLUGIN_ROOT}/skills/job-tracker-pipeline/scripts/tracker_cli.py"

usage() {
  cat <<'EOF'
Usage: setup.sh [--state-dir <dir>] [--resume <local-path-or-url>]

Initializes the reusable Python virtual environment with Playwright and pypdf,
freezes requirements.txt, checks local Chrome and LaTeX/PDF binaries, initializes
tracker.db + tracker.md if absent, and optionally copies or downloads the resume.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --state-dir)
      STATE_DIR="$2"
      shift 2
      ;;
    --resume)
      RESUME_SOURCE="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

mkdir -p "${STATE_DIR}/screenshots" "${STATE_DIR}/resumes" "${STATE_DIR}/storybank" "${STATE_DIR}/applications" "${STATE_DIR}/outreach/drafts" "${STATE_DIR}/chrome-profile" "${STATE_DIR}/tmp"
chmod 700 "${STATE_DIR}" "${STATE_DIR}/chrome-profile" "${STATE_DIR}/outreach" "${STATE_DIR}/outreach/drafts" "${STATE_DIR}/applications"

VENV_DIR="${STATE_DIR}/.venv"
if [[ ! -x "${VENV_DIR}/bin/python" || ! -x "${VENV_DIR}/bin/pip" ]]; then
  rm -rf "${VENV_DIR}"
  if ! python3 -m venv "${VENV_DIR}" >/dev/null 2>&1; then
    echo "INFO: ensurepip unavailable; creating venv with --without-pip and bootstrapping pip..." >&2
    python3 -m venv --without-pip "${VENV_DIR}"
    curl -fsSL https://bootstrap.pypa.io/get-pip.py | "${VENV_DIR}/bin/python"
  fi
fi

if ! "${VENV_DIR}/bin/python" -c "import playwright" >/dev/null 2>&1; then
  "${VENV_DIR}/bin/pip" install playwright
fi
if ! "${VENV_DIR}/bin/python" -c "import pypdf" >/dev/null 2>&1; then
  "${VENV_DIR}/bin/pip" install pypdf || echo "WARNING: failed to install pypdf; CLI Poppler/Ghostscript fallbacks will be used." >&2
fi
"${VENV_DIR}/bin/pip" freeze > "${STATE_DIR}/requirements.txt"

PW_VERSION="$("${VENV_DIR}/bin/python" -c "import importlib.metadata; print(importlib.metadata.version('playwright'))")"
PYPDF_VERSION="$("${VENV_DIR}/bin/python" -c "import importlib.metadata; print(importlib.metadata.version('pypdf'))" 2>/dev/null || echo missing)"

CHROME_BIN=""
for candidate in \
  /opt/google/chrome/chrome \
  /usr/bin/google-chrome-stable \
  /usr/bin/google-chrome \
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"; do
  if [[ -x "${candidate}" ]]; then
    CHROME_BIN="${candidate}"
    break
  fi
done
if [[ -z "${CHROME_BIN}" ]]; then
  echo "WARNING: Google Chrome binary not found at standard Linux/macOS paths." >&2
fi

RESUME_DEST=""
if [[ -n "${RESUME_SOURCE}" ]]; then
  clean_src="${RESUME_SOURCE%%\?*}"
  clean_src="${clean_src%%#*}"
  base_name="$(basename "${clean_src}")"
  base_name="$(printf '%s' "${base_name}" | tr -cs 'A-Za-z0-9._-' '_')"
  if [[ -z "${base_name}" || "${base_name}" == "." || "${base_name}" == ".." || "${base_name}" != *.* ]]; then
    base_name="resume.pdf"
  fi
  RESUME_DEST="${STATE_DIR}/${base_name}"
  if [[ "${RESUME_SOURCE}" =~ ^https?:// ]]; then
    curl -fsSL "${RESUME_SOURCE}" -o "${RESUME_DEST}"
  else
    cp "${RESUME_SOURCE}" "${RESUME_DEST}"
  fi
  chmod 600 "${RESUME_DEST}"
fi

TRACKER="${STATE_DIR}/tracker.md"
if [[ -f "${TRACKER_CLI}" ]]; then
  python3 "${TRACKER_CLI}" --state-dir "${STATE_DIR}" init >/dev/null || true
fi
if [[ ! -f "${TRACKER}" ]]; then
  cat > "${TRACKER}" <<'EOF'
# Job Application Tracker

## Pending Manual Verifications

| # | Company | Role | ATS | Gate | Link | Notes |
|---|---|---|---|---|---|---|

## Submitted

| Date | Company | Role | Link | Screenshot | Notes |
|---|---|---|---|---|---|

## Skipped

| Company | Role | Link | Reason |
|---|---|---|---|
EOF
  chmod 600 "${TRACKER}"
fi

echo "SETUP_OK"
echo "state_dir=${STATE_DIR}"
echo "python=${VENV_DIR}/bin/python"
echo "playwright=${PW_VERSION}"
echo "pypdf=${PYPDF_VERSION}"
echo "pdflatex=$(command -v pdflatex || echo missing)"
echo "lualatex=$(command -v lualatex || echo missing)"
echo "pdftoppm=$(command -v pdftoppm || echo missing)"
echo "pdfinfo=$(command -v pdfinfo || echo missing)"
echo "pdftotext=$(command -v pdftotext || echo missing)"
echo "pdffonts=$(command -v pdffonts || echo missing)"
echo "pdfunite=$(command -v pdfunite || echo missing)"
echo "gs=$(command -v gs || echo missing)"
echo "soffice=$(command -v soffice || echo missing)"
echo "requirements=${STATE_DIR}/requirements.txt"
echo "chrome=${CHROME_BIN:-missing}"
if [[ -n "${RESUME_DEST}" ]]; then
  echo "resume=${RESUME_DEST} ($(wc -c < "${RESUME_DEST}") bytes)"
fi
echo "tracker=${TRACKER}"
echo "tracker_db=${STATE_DIR}/tracker.db"
