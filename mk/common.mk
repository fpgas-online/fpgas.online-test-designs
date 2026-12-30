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
# openFPGALoader's board name for each board and variant (issue #527)
# ---------------------------------------------------------------------------
#
# The program-<board> targets of a design whose builds honour VARIANT call `$(call ofl_board,BOARD,$(VARIANT))`.
# The names are those of the fpgas.online build of openFPGALoader (mithro/openFPGALoader 2e5bcf3, src/board.hpp:
# "arty" and "arty_a7_100t" at lines 148 and 150, "netv2" and "netv2_100" at lines 243 and 245). An SRAM load finds
# its FPGA by JTAG IDCODE and uses none of the board's part, but a flash write (-f) loads the SPI bridge of that part
# (src/xilinx.cpp load_bridge), so the name must be the variant's. A variant with no name here stops make with an
# error, never a guess. tests/test_program_board.py holds every target to this table.
OFL_BOARD.arty.a7-35   := arty
OFL_BOARD.arty.a7-100  := arty_a7_100t
OFL_BOARD.netv2.a7-35  := netv2
OFL_BOARD.netv2.a7-100 := netv2_100
ofl_board = $(or $(OFL_BOARD.$(1).$(2)),$(error no openFPGALoader board for $(1) variant '$(2)': add it to OFL_BOARD in mk/common.mk))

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
