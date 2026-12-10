#!/usr/bin/env bash

# Relaunch under Git Bash if not already in Bash
if [ -z "${BASH_VERSION:-}" ]; then
    echo "Re-launching under Git Bash..."
    exec bash "$(realpath "$0")" "$@"
fi

set -euo pipefail

# ------------------------------------------------------------
#  Resolve script directory (must come BEFORE any use)
# ------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# (Optional debug)
echo "Shell: $SHELL"
echo "SCRIPT_DIR = $SCRIPT_DIR"


# ------------------------------------------------------------
#  Color definitions
# ------------------------------------------------------------
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
MAGENTA='\033[0;35m'
CYAN='\033[0;36m'
BOLD='\033[1m'
RESET='\033[0m'

section() {
    echo -e "${BOLD}${CYAN}=== $1 ===${RESET}"
}

ok() {
    echo -e "${GREEN}$1${RESET}"
}

warn() {
    echo -e "${YELLOW}$1${RESET}"
}

err() {
    echo -e "${RED}$1${RESET}"
}


# ============================================================
#  Climatology Plugin — Windows Build Script (Bash Version)
#  Works in Git Bash / MSYS2 / MINGW64 / WSL
#  Builds Debug + RelWithDebInfo using MSVC
#  Auto‑copies plugin DLL/PDB into OpenCPN dev tree
# ============================================================


# ------------------------------------------------------------
#  Automatic OpenCPN build tree detection
# ------------------------------------------------------------
detect_ocpn_tree() {
    local start="$SCRIPT_DIR"
    local dir="$start"

    while [[ "$dir" != "/" ]]; do
        # Look for a CMake build directory
        if [[ -d "$dir/build" ]]; then
            # Check for MSVC Debug plugin folder
            if [[ -d "$dir/build/Debug/plugins" ]]; then
                echo "$dir/build/Debug/plugins"
                return 0
            fi

            # Check for MSVC RelWithDebInfo plugin folder
            if [[ -d "$dir/build/RelWithDebInfo/plugins" ]]; then
                echo "$dir/build/RelWithDebInfo/plugins"
                return 0
            fi
        fi

        # Move up one directory
        dir="$(dirname "$dir")"
    done

    # Fallback if nothing found
    echo ""
    return 1
}

# ------------------------------------------------------------
#  USe Windows username (Git Bash / MSYS2 / WSL / Linux)
# ------------------------------------------------------------
WINUSER="${USER:-${USERNAME:-unknown}}"
if [[ "$WINUSER" == "unknown" ]]; then
    err "Could not determine Windows username."
    exit 1
fi


# User-specific paths
# ------------------------------------------------------------
#  wxWidgets root (CONFIG-mode)
# ------------------------------------------------------------
# Example: export wxWidgets_ROOT_DIR="/c/Users/fcgle/source/wxWidgets"
wxWidgets_ROOT_DIR="/c/Users/$WINUSER/source/wxWidgets"

if [[ ! -d "$wxWidgets_ROOT_DIR" ]]; then
    err "wxWidgets directory not found:"
    err "  $wxWidgets_ROOT_DIR"
    exit 1
fi
export wxWidgets_ROOT_DIR
echo "wxWidgets_ROOT_DIR = $wxWidgets_ROOT_DIR"

# ------------------------------------------------------------
#  OpenCPN dev tree early
# ------------------------------------------------------------
# Example: OCPN_ROOT="/c/Users/$WINUSER/source/opencpn"
OCPN_DEV=""   # Prevent set -u from killing the script
detect_ocpn_tree() {
    local root="/c/Users/$WINUSER/Source/opencpn"

    if [[ -d "$root/build/Debug/plugins" ]]; then
        echo "$root/build/Debug/plugins"
        return 0
    fi

    if [[ -d "$root/build/RelWithDebInfo/plugins" ]]; then
        echo "$root/build/RelWithDebInfo/plugins"
        return 0
    fi

    echo ""
    return 1
}


# ------------------------------------------------------------
#  Plugin build directory
# ------------------------------------------------------------
PLUGIN_BUILD="${SCRIPT_DIR}/build"

section "Cleaning build directory"
rm -rf "$PLUGIN_BUILD"
mkdir -p "$PLUGIN_BUILD"
cd "$PLUGIN_BUILD"

# ------------------------------------------------------------
#  CONFIGURE PLUGIN
# ------------------------------------------------------------
echo
echo "Using wxWidgets from: $wxWidgets_ROOT_DIR"
section "Configuring plugin"


cmake -T v143 -A Win32 -DOCPN_TARGET=MSVC \
  -DwxWidgets_ROOT_DIR="$wxWidgets_ROOT_DIR" \
  .. > cmake_configure_log.txt 2>&1

ok "CMake configure OK."


# ------------------------------------------------------------
#  BUILD DEBUG and RELWITHDEBINFO in PARALLEL
# ------------------------------------------------------------
echo
section "Building Debug"

cmake --build . --target package --config Debug --parallel \
  > buildlog-debug.txt 2>&1

ok "Debug build OK."

# ------------------------------------------------------------
#  BUILD RELWITHDEBINFO
# ------------------------------------------------------------
echo
section "Building RelWithDebInfo"

cmake --build . --target package --config RelWithDebInfo \
  > buildlog-rdeb.txt 2>&1

ok "RelWithDebInfo build OK."

# ------------------------------------------------------------
#  Copy DLL/PDB into known OpenCPN Debug plugin directory
# ------------------------------------------------------------

OCPN_DEV="/c/Users/$WINUSER/Source/opencpn/build/Debug/plugins"

section "Copying plugin DLL/PDB into OpenCPN dev tree"

if [[ -d "$OCPN_DEV" ]]; then
    for cfg in Debug RelWithDebInfo; do
        if compgen -G "$cfg/*.dll" > /dev/null; then
            cp -v "$cfg"/*.dll "$OCPN_DEV"
        fi
        if compgen -G "$cfg/*.pdb" > /dev/null; then
            cp -v "$cfg"/*.pdb "$OCPN_DEV"
        fi
    done
else
    warn "OpenCPN plugin directory not found:"
    warn "  $OCPN_DEV"
    warn "Skipping DLL/PDB copy."
fi

cd "$SCRIPT_DIR"

# ------------------------------------------------------------
#  RUN CLOUDSMITH METADATA INJECTION
# ------------------------------------------------------------
echo
section "Running cloudsmith-upload.sh"

if [[ -f "./build/cloudsmith-upload.sh" ]]; then
    (
        cd ./build
        bash ./cloudsmith-upload.sh
    )
else
    warn "cloudsmith-upload.sh not found."
    warn "Expected: ./build/cloudsmith-upload.sh"
fi


section "Build complete"
ok "Debug + RelWithDebInfo builds are ready."
echo -e "Plugin deployed to: ${BOLD}$OCPN_DEV${RESET}"
echo -e "wxWidgets used from: ${BOLD}$wxWidgets_ROOT_DIR${RESET}"


# NOTES
# Full build log build/output.txt (Debug + RelWithDebInfo)
# The tarball is always the RelWithDebInfo package.
# OpenCPN plugin packaging rules:
# Debug build → used only for local debugging
# RelWithDebInfo build → used for packaging
# CPack → always packages the RelWithDebInfo artifacts
# So this file:
#     weather_routing_pi-1.15.45.7-msvc-x86-wx32-10.0.26200-MSVC.tar.gz
# contains:
#    The RelWithDebInfo DLL
#    The metadata (after  ./cloudsmith-upload.sh is run)
#    The XML manifest
#    The plugin resources
#    This is the file you would upload to Cloudsmith