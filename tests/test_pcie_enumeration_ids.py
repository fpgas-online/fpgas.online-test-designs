"""The PCIe device IDs designs/pcie-enumeration/host/test_pcie_enumeration.py expects, against their sources (#440).

Which ID a pcie-enumeration bitstream enumerates as depends on its PCIe core:

- The two Yosys flows (yosys-nextpnr, yosys-vivado) use the open-source core from the pcie_7x submodule, whose
  `pcie_7x` module sets `CFG_DEV_ID`, and LitePCIe's PHY emits no IP of its own (external_hard_ip).
- The pure Vivado flow (vivado-vivado) generates Xilinx's pcie_7x IP, to which LitePCIe's S7PCIEPHY gives
  `"Device_ID": 7020 + nlanes`.

These tests read both values from the sources the repository pins and the lane count from the designs, so the
host test's constants cannot drift from the gateware again: issue #440 took the open-source core's 7011 for a
mistake because the host test called it "the LitePCIe default".
"""

import importlib.util
import pathlib
import re
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
DESIGN = REPO / "designs" / "pcie-enumeration"
PCIE_7X = DESIGN / "gateware" / "pcie_7x"
_spec = importlib.util.spec_from_file_location("test_pcie_enumeration", DESIGN / "host" / "test_pcie_enumeration.py")
host = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(host)

# The pcie_7x submodule commit at which CFG_DEV_ID was read as 16'h7011 (src/pcie_7x.v:11). The test reads it from
# the checked-out source as well (test_pcie_7x_id_is_the_cores_default; the CI job that runs every test checks
# out submodules, #446); the pin makes moving the submodule a test failure until this has been updated with it.
PCIE_7X_READ_AT = "fbf811181cb081dfc8196fd1c24890f13c99deef"


def design_lanes(board):
    """The lane count a design asks for, from its `platform.request("pcie_xN")`."""
    source = (DESIGN / "gateware" / f"pcie_soc_{board}.py").read_text()
    lanes = re.findall(r'platform\.request\("pcie_x(\d+)"\)', source)
    assert len(lanes) == 1, f"pcie_soc_{board}.py: expected one pcie_xN request, found {lanes}"
    return int(lanes[0])


@pytest.mark.parametrize("board", sorted(host.LANES))
def test_lanes_match_the_design(board):
    assert host.LANES[board] == design_lanes(board)


def test_xilinx_ip_id_is_litepcies_formula():
    spec = importlib.util.find_spec("litepcie.phy.s7pciephy")
    assert spec is not None, "litepcie is not installed: install the build extra (uv sync --extra build)"
    src = pathlib.Path(spec.origin).read_text()
    assert re.search(r"^\s*device_id\s*=\s*7020\s*\+\s*self\.nlanes\s*$", src, re.M), (
        "LitePCIe's S7PCIEPHY no longer sets device_id = 7020 + self.nlanes: read add_sources() again"
    )
    assert re.search(r'"Device_ID"\s*:\s*device_id\s*,', src), "S7PCIEPHY no longer passes Device_ID to the IP"
    for board in host.LANES:
        assert host.xilinx_ip_device_id(design_lanes(board)) == str(7020 + design_lanes(board))
    assert host.expected_device_id("vivado-vivado", "netv2") == "7021"


def test_pcie_7x_submodule_is_the_one_read():
    out = subprocess.run(
        ["git", "-C", str(REPO), "ls-tree", "HEAD", str(PCIE_7X.relative_to(REPO))],
        capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    assert out[1:3] == ["commit", PCIE_7X_READ_AT], (
        f"the pcie_7x submodule is at {out[2:3]}, not {PCIE_7X_READ_AT}, where CFG_DEV_ID was read as "
        f"{host.PCIE_7X_DEVICE_ID}: read src/pcie_7x.v at the new commit and update both"
    )


def test_pcie_7x_id_is_the_cores_default():
    """Read CFG_DEV_ID from the pinned core's source: the submodule must be checked out (#446)."""
    core, wrapper = PCIE_7X / "src" / "pcie_7x.v", PCIE_7X / "src" / "litepcie_pcie_s7.v"
    assert core.is_file(), (
        f"{core.relative_to(REPO)} is missing: the pcie_7x submodule is not checked out, and this test reads the "
        "core's CFG_DEV_ID from it. Run: git submodule update --init designs/pcie-enumeration/gateware/pcie_7x "
        "(.gitmodules gives an https URL; where git uses ssh only, give the ssh URL for that one command: git -c "
        "submodule.designs/pcie-enumeration/gateware/pcie_7x.url=git@github.com:regymm/pcie_7x.git submodule update "
        "--init designs/pcie-enumeration/gateware/pcie_7x, #448)"
    )
    lines = core.read_text().splitlines()
    found = [(n, m.group(1)) for n, line in enumerate(lines, 1)
             if (m := re.search(r"parameter\s+CFG_DEV_ID\s*=\s*16'h([0-9A-Fa-f]{4})", line))]  # fmt: skip
    assert len(found) == 1, f"{core.relative_to(REPO)}: expected one CFG_DEV_ID parameter, found {found}"
    line_no, dev_id = found[0]
    print(f"read CFG_DEV_ID = 16'h{dev_id} from {core.relative_to(REPO)}:{line_no}")  # shown by the CI job's -s run
    assert dev_id.lower() == host.PCIE_7X_DEVICE_ID
    assert ".CFG_DEV_ID" not in wrapper.read_text(), "litepcie_pcie_s7.v now overrides CFG_DEV_ID: read it again"


@pytest.mark.parametrize(
    "flow, expected", [("yosys-nextpnr", "7011"), ("yosys-vivado", "7011"), ("vivado-vivado", "7021")]
)
def test_expected_device_id_by_flow(flow, expected):
    assert host.expected_device_id(flow, "netv2") == expected
    assert host.expected_device_id(flow, "acorn") == expected


def test_flow_from_the_bitstreams_build_directory():
    assert host.flow_from_bitstream("build/netv2-a7-35-yosys-nextpnr/gateware/kosagi_netv2.bit") == "yosys-nextpnr"
    assert host.flow_from_bitstream("/x/build/netv2-a7-100-vivado-vivado/gateware/kosagi_netv2.bit") == "vivado-vivado"
    assert host.flow_from_bitstream("build/netv2-a7-35-yosys-vivado/gateware/kosagi_netv2.bit") == "yosys-vivado"
    assert host.flow_from_bitstream("Uploads/kosagi_netv2.bit") is None


def test_resolve_prefers_override_then_flow_then_path():
    vivado = "build/netv2-a7-35-vivado-vivado/gateware/kosagi_netv2.bit"
    assert host.resolve_device_id("netv2", None, vivado, "7024") == "7024"
    assert host.resolve_device_id("netv2", "yosys-nextpnr", vivado) == "7011"
    assert host.resolve_device_id("netv2", None, vivado) == "7021"


@pytest.mark.parametrize("bitstream", [None, "Uploads/kosagi_netv2.bit"])
def test_resolve_fails_loud_when_the_flow_is_unknown(bitstream):
    with pytest.raises(ValueError, match="cannot tell which flow"):
        host.resolve_device_id("netv2", None, bitstream)


@pytest.mark.parametrize("bad", ["70111", "xyz1", "0x7011"])
def test_resolve_rejects_a_malformed_override(bad):
    with pytest.raises(ValueError, match="four hex digits"):
        host.resolve_device_id("netv2", None, None, bad)


def test_main_exits_with_a_usage_error_when_the_flow_is_unknown():
    out = subprocess.run(
        [sys.executable, str(DESIGN / "host" / "test_pcie_enumeration.py"), "--board", "netv2"],
        capture_output=True, text=True,
    )  # fmt: skip
    assert out.returncode == 2
    assert "cannot tell which flow" in out.stderr
