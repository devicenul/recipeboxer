#!/usr/bin/env bash
# ==============================================================================
# RecipeBoxer — Cross-Platform POSIX Setup Script (macOS / Linux)
# ==============================================================================
# Detects Python 3.10+, bootstraps an isolated virtual environment (.venv),
# upgrades build packaging tools (pip, wheel, setuptools), installs production
# and development dependencies, and performs an editable project install.
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${SCRIPT_DIR}/.venv"

echo "======================================================================"
echo " RecipeBoxer — Environment Bootstrap & Setup"
echo "======================================================================"

# 1. Locate compatible Python 3.10+ interpreter from PATH candidates
echo "[1/5] Checking for Python 3.10+ in PATH..."

PYTHON_BIN=""

# Prefer the default python3/python; if missing or older than 3.10, fall back to
# versioned interpreters (newest first) so hosts with an old default python3 but
# a newer python3.1x installed still work.
PYTHON_CANDIDATES=(
    "python3"
    "python"
    "python3.14"
    "python3.13"
    "python3.12"
    "python3.11"
    "python3.10"
)

for cand in "${PYTHON_CANDIDATES[@]}"; do
    if command -v "$cand" >/dev/null 2>&1; then
        if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
            PYTHON_BIN="$(command -v "$cand")"
            break
        fi
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo "ERROR: Python 3.10 or higher is required but not found in PATH." >&2
    echo "Please install Python 3.10+ and ensure it is available in your PATH." >&2
    exit 1
fi

PY_VERSION="$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")')"
echo "Found compatible Python: ${PYTHON_BIN} (v${PY_VERSION})"

# 2. Bootstrap or reuse isolated virtual environment (.venv)
# Check if SCRIPT_DIR is on Android shared storage or a filesystem where symlinks are unsupported
# (e.g. virtiofs backed by Android FUSE /storage/emulated or /mnt/shared), which requires redirecting
# virtual environment and caches to local ext4 storage to prevent symlink failures and FUSE overhead.
PHYS_DIR="$(cd "${SCRIPT_DIR}" && pwd -P 2>/dev/null || echo "${SCRIPT_DIR}")"
USE_LOCAL_CACHE=0

if [ -n "${VENV_DIR:-}" ] && [ "${VENV_DIR}" != "${SCRIPT_DIR}/.venv" ]; then
    TARGET_VENV_DIR="${VENV_DIR}"
else
    _TEST_SYMLINK="${SCRIPT_DIR}/.symlink_test_$$"
    if [[ "${PHYS_DIR}" == /mnt/shared* ]] || [[ "${PHYS_DIR}" == /storage/emulated* ]] || ! ln -s . "${_TEST_SYMLINK}" 2>/dev/null; then
        USE_LOCAL_CACHE=1
        PHYS_SHA="$(printf "%s" "${PHYS_DIR}" | sha1sum | cut -c1-8)"
        PROJECT_CACHE_DIR="${PROJECT_CACHE_DIR:-${HOME}/.cache/projects/$(basename "${SCRIPT_DIR}")-${PHYS_SHA}}"
        TARGET_VENV_DIR="${PROJECT_CACHE_DIR}/venv"
        export PYTHONPYCACHEPREFIX="${PROJECT_CACHE_DIR}/pycache"
        mkdir -p "${PROJECT_CACHE_DIR}"
    else
        rm -f "${_TEST_SYMLINK}" 2>/dev/null || true
        TARGET_VENV_DIR="${VENV_DIR}"
    fi
fi

echo "[2/5] Setting up virtual environment at ${TARGET_VENV_DIR}..."

if [ ! -d "${TARGET_VENV_DIR}" ] || [ ! -f "${TARGET_VENV_DIR}/bin/python" ]; then
    echo "Creating new isolated virtual environment..."
    "$PYTHON_BIN" -m venv "${TARGET_VENV_DIR}"
else
    echo "Existing virtual environment detected. Reusing ${TARGET_VENV_DIR}."
fi

TARGET_PYTHON="${TARGET_VENV_DIR}/bin/python"

if [ ! -x "${TARGET_PYTHON}" ]; then
    echo "ERROR: Virtual environment Python binary not found at ${TARGET_PYTHON}." >&2
    exit 1
fi

# Set up workspace wrapper proxies if venv is redirected to external cache directory
if [ "${TARGET_VENV_DIR}" != "${VENV_DIR}" ]; then
    mkdir -p "${VENV_DIR}/bin"

    cat << EOF > "${VENV_DIR}/bin/python"
#!/usr/bin/env bash
exec "${TARGET_PYTHON}" "\$@"
EOF
    chmod +x "${VENV_DIR}/bin/python"

    cat << EOF > "${VENV_DIR}/bin/pip"
#!/usr/bin/env bash
exec "${TARGET_VENV_DIR}/bin/pip" "\$@"
EOF
    chmod +x "${VENV_DIR}/bin/pip"

    cat << EOF > "${VENV_DIR}/bin/pytest"
#!/usr/bin/env bash
exec "${TARGET_VENV_DIR}/bin/pytest" "\$@"
EOF
    chmod +x "${VENV_DIR}/bin/pytest"

    cat << EOF > "${VENV_DIR}/bin/recipeboxer"
#!/usr/bin/env bash
exec "${TARGET_VENV_DIR}/bin/recipeboxer" "\$@"
EOF
    chmod +x "${VENV_DIR}/bin/recipeboxer"

    cat << EOF > "${VENV_DIR}/bin/activate"
# Source isolated virtual environment on local ext4 filesystem
source "${TARGET_VENV_DIR}/bin/activate"
EOF
fi

VENV_PYTHON="${TARGET_PYTHON}"
VENV_PIP="${TARGET_VENV_DIR}/bin/pip"

# 3. Upgrade core packaging tools (pip, wheel, setuptools)
echo "[3/5] Upgrading build tools (pip, wheel, setuptools)..."
"${VENV_PYTHON}" -m pip install --upgrade pip wheel setuptools

# 4. Install production, dev dependencies, and editable project
echo "[4/5] Installing dependencies and package in editable mode..."

if [ -f "${SCRIPT_DIR}/requirements.txt" ]; then
    echo "Installing production dependencies from requirements.txt..."
    "${VENV_PYTHON}" -m pip install -r "${SCRIPT_DIR}/requirements.txt"
fi

if [ -f "${SCRIPT_DIR}/requirements-dev.txt" ]; then
    echo "Installing development dependencies from requirements-dev.txt..."
    "${VENV_PYTHON}" -m pip install -r "${SCRIPT_DIR}/requirements-dev.txt"
fi

echo "Installing RecipeBoxer in editable mode (-e .)..."
"${VENV_PYTHON}" -m pip install -e "${SCRIPT_DIR}"

# Build frontend SPA if not already built and npm is available
if [ -f "${SCRIPT_DIR}/frontend/package.json" ] && [ ! -f "${SCRIPT_DIR}/recipeboxer/api/static/index.html" ]; then
    if command -v npm >/dev/null 2>&1; then
        echo "Building frontend React SPA into recipeboxer/api/static/..."
        (
            cd "${SCRIPT_DIR}/frontend"
            if [ ! -d node_modules ]; then
                npm ci --no-audit --no-fund
            fi
            npm run build
        )
    else
        echo "WARN: npm not found; skipping frontend SPA build. Run 'cd frontend && npm ci && npm run build' to build the UI."
    fi
fi

# 5. Verify installation & display version banner
echo "[5/5] Verifying installation..."
RECIPEBOXER_VERSION="$("${VENV_PYTHON}" -c "import recipeboxer; print(recipeboxer.__version__)")"

echo "======================================================================"
echo " RecipeBoxer v${RECIPEBOXER_VERSION} setup completed successfully!"
echo " Virtual environment: ${TARGET_VENV_DIR}"
if [ "${TARGET_VENV_DIR}" != "${VENV_DIR}" ]; then
    echo " Workspace wrapper proxy: ${VENV_DIR}"
fi
echo ""
echo " Quick start:"
echo "   Activate: source .venv/bin/activate"
echo "   Run:      ./run.sh  (or: recipeboxer)"
echo "   Test:     ./test.sh (or: pytest)"
echo "======================================================================"
exit 0
