#!/usr/bin/env bash
# designs/pcie-enumeration/build_in_container.sh BOARD VARIANT [STAGE...]
#
# Builds one PCIe enumeration bitstream inside the regymm/openxc7 image, as .github/workflows/pcie-enumeration-build.yml
# does: each of its five jobs runs this script, one stage per step, so every step keeps its own time limit (#487).
# Run with no STAGE, it does every stage in order: the README and `make build-pcie-enumeration` run it that way, in
# `docker run` of the image at the digest the workflow pins (tests/test_pcie_enumeration_workflow.py checks that the
# three name the same image and the same command).
#
#   BOARD    netv2 (gateware/pcie_soc_netv2.py) or acorn (gateware/pcie_soc_acorn.py)
#   VARIANT  the script's --variant: a7-35 or a7-100 (netv2); cle-215+, cle-215 or cle-101 (acorn)
#   STAGE    install  the pinned cross compiler, curl and git from Ubuntu's archive, then uv
#            deps     the Python packages: scripts/uv_sync_retry.sh --extra build
#            prepare  the image's two workarounds (README, "openXC7 Toolchain Workarounds"): patch the GTP site types,
#                     clear the chipdb cache so it is made again from them, and put the FASM fixup wrapper in front of
#                     fasm2frames
#            build    the bitstream, with the image's chipdb, prjxray database and nextpnr-xilinx Python directories
#
# It runs as root (apt-get), in the image's Ubuntu, from the repository's top directory, which it finds from its own
# path. Bash, not Python: it runs before uv has installed any Python, and the image promises none.
set -euo pipefail

usage() {
    echo "usage: $0 netv2|acorn VARIANT [install|deps|prepare|build ...]" >&2
    exit 2
}

[ $# -ge 2 ] || usage
board=$1
variant=$2
shift 2
case "$board" in
    netv2) script=designs/pcie-enumeration/gateware/pcie_soc_netv2.py ;;
    acorn) script=designs/pcie-enumeration/gateware/pcie_soc_acorn.py ;;
    *) usage ;;
esac
stages=("$@")
[ ${#stages[@]} -gt 0 ] || stages=(install deps prepare build)
for stage in "${stages[@]}"; do
    case "$stage" in install | deps | prepare | build) ;; *) usage ;; esac
done

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
# uv's installer puts uv in ~/.local/bin; the image's prjxray tools (fasm2frames among them) are in /prjxray/env/bin.
# The order is the one the workflow's $GITHUB_PATH lines gave before #487 (each new line went in front).
export PATH="/prjxray/env/bin:$HOME/.local/bin:$PATH"

for stage in "${stages[@]}"; do
    echo "== $stage: $board $variant"
    case "$stage" in
        install)
            # Pinned to noble's release pocket (#98): an update to the archive cannot change the BIOS of a commit that
            # changed nothing. If the archive drops them, apt-get stops here, red and named.
            apt-get update
            apt-get install -y gcc-riscv64-unknown-elf=13.2.0-11ubuntu1+12 \
                binutils-riscv64-unknown-elf=2.42-1ubuntu1+6 curl git
            curl -LsSf https://astral.sh/uv/install.sh | sh
            ;;
        deps)
            bash scripts/uv_sync_retry.sh --extra build
            ;;
        prepare)
            uv run python designs/_shared/patch_gtp_sitetype.py \
                /nextpnr-xilinx/xilinx/external/nextpnr-xilinx-meta/artix7/site_type_GTPE2_CHANNEL.json \
                /nextpnr-xilinx/xilinx/external/nextpnr-xilinx-meta/artix7/site_type_GTPE2_COMMON.json
            rm -f /chipdb/*.bin
            if [ ! -f /prjxray/env/bin/fasm2frames.real ]; then
                mv /prjxray/env/bin/fasm2frames /prjxray/env/bin/fasm2frames.real
            fi
            cp designs/_shared/fasm2frames_wrapper.py /prjxray/env/bin/fasm2frames
            chmod +x /prjxray/env/bin/fasm2frames
            ;;
        build)
            CHIPDB=/chipdb \
                PRJXRAY_DB_DIR=/nextpnr-xilinx/xilinx/external/prjxray-db \
                NEXTPNR_XILINX_PYTHON_DIR=/nextpnr-xilinx/xilinx/python \
                GIT_CEILING_DIRECTORIES="$PWD" \
                uv run python "$script" --variant "$variant" --toolchain openxc7 --build
            ;;
    esac
done
