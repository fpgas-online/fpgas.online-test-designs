# mk/common.mk — Shared rules for FPGA test design Makefiles
#
# Include this from any designs/<test>/Makefile:
#   include ../../mk/common.mk
#
# Provides:
#   - VENV_DIR, PYTHON, UV variables
#   - Targets: install-litex, install-toolchains, setup, clean-venv

# Use bash for recipes. Xilinx's /opt/Xilinx/*/Vivado/settings64.sh uses
# bash `source` (not the POSIX `.`), so dash (Debian's /bin/sh) cannot
# execute it. Forcing bash keeps the Vivado recipes portable.
SHELL := /bin/bash

# ---------------------------------------------------------------------------
# Paths (relative to repo root)
# ---------------------------------------------------------------------------

# Locate the repo root relative to the including Makefile.
# Each design Makefile is at designs/<test>/Makefile, so ../../ is the root.
REPO_ROOT  ?= $(realpath $(dir $(lastword $(MAKEFILE_LIST)))/..)
VENV_DIR   ?= $(REPO_ROOT)/.venv
UV         ?= uv

# Python inside the venv (via uv run)
PYTHON     := $(UV) run python

# ---------------------------------------------------------------------------
# Set-up targets: the commands CI runs (issue #488)
# ---------------------------------------------------------------------------
#
# install-toolchains runs scripts/install_toolchains.py, the script every build job in CI runs, with every kind
# (openXC7, iCE40 and the RISC-V cross compiler): apt packages and the openXC7 snap, installed system-wide, so
# nothing here changes PATH. install-litex runs CI's "Install Python dependencies" step: uv sync, with the build
# extra, into the repository's .venv. tests/test_install_toolchains.py holds both to CI's commands.

.PHONY: install-litex install-toolchains setup clean-venv

## Install LiteX and every Python package the builds use, as CI does
install-litex:
	cd $(REPO_ROOT) && bash scripts/uv_sync_retry.sh --extra build

## Install the FPGA toolchains and the cross compiler, as CI does (needs sudo, apt and snapd)
install-toolchains:
	python3 $(REPO_ROOT)/scripts/install_toolchains.py openxc7 ice40 riscv

## Full setup: the Python packages and the toolchains
setup: install-litex install-toolchains
	@echo ""
	@echo "=== Environment ready ==="
	@echo "The make targets and designs/README.md's commands build with it."

## Remove the virtual environment (the toolchains are system packages: remove them with apt and snap)
clean-venv:
	rm -rf $(VENV_DIR)
