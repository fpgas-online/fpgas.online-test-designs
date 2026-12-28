# DDR Memory Test

## Purpose

Verify that DDR3 or SDRAM memory connected to the FPGA is functional and reliable. This test exercises the memory controller, PHY calibration, and data integrity using LiteX BIOS built-in memory tests.

## Target Boards

| Board | Memory Type | Size | Data Width | Status |
|-------|------------|------|------------|--------|
| [Digilent Arty A7](../hardware/arty-a7.md) | DDR3 | 256 MB | 16-bit | Active |
| [Kosagi NeTV2](../hardware/netv2.md) | DDR3 | 512 MB | 32-bit | Active |
| [Sqrl Acorn CLE-215+](../hardware/acorn.md) | DDR3 | 1 GB | 16-bit | Active |
| [LiteFury](../hardware/acorn.md) | DDR3 | 512 MB | 16-bit | Active |

The host script below, `designs/ddr-memory/host/test_ddr.py`, takes `--board arty` or `--board netv2` only. The
Acorn's boot check does not run it: its `ddr` test is the DRAM self-test, run over PCIe ("the DRAM self-test over
the whole DRAM: no errors, bandwidth at least the variant's minimum", `verify/src/fpgas_online_verify/boards/acorn/suite.py`;
how it works is in `boards/acorn/bist.py`).

## Prerequisites

- FPGA programmed with DDR memory test bitstream (LiteX SoC with SDRAM enabled)
- UART connection for reading test results
- No other DRAM access during test (test runs at boot before any application firmware)

## How It Works

### Step 1: DRAM Initialization

On boot, the LiteX BIOS automatically initializes the DRAM subsystem:

1. **PHY initialization:** Configures the DDR PHY timing parameters (CAS latency, write leveling delays, etc.)
2. **Read leveling:** Adjusts read DQS delays to center the data eye for each byte lane.
3. **Write leveling:** Adjusts write DQS delays relative to CK for each byte lane.
4. **Calibration:** Fine-tunes all timing parameters for reliable operation at the target frequency.

All calibration results are printed over UART as they complete.

### Step 2: Memory Size

The host script does not check the size. It prints the size it expects for the board (`EXPECTED_DRAM_SIZE` in
`test_ddr.py`: 256 MB on the Arty, 512 MB on the NeTV2) and compares nothing with it. What the BIOS prints about
the size is LiteX's.

### Step 3: Built-in Memtest

The LiteX BIOS runs its built-in memory test suite, which includes:

| Test Pattern | Description | What It Catches |
|-------------|-------------|-----------------|
| Walking 1s | Shifts a single `1` bit through each position | Stuck-at-0 faults, data line shorts |
| Walking 0s | Shifts a single `0` bit through each position | Stuck-at-1 faults, data line shorts |
| Address bus test | Writes unique patterns to power-of-2 addresses | Address line faults, aliasing |
| Random data | Writes pseudo-random patterns and reads back | Intermittent faults, pattern sensitivity |

The BIOS tests a configurable region of memory (typically the first few MB).

The host script does not see these patterns one by one: it reads only the BIOS's final `Memtest OK` or
`Memtest KO` line.

### Step 4: Result Reporting

Results are printed over UART:

- **Pass:** `Memtest OK`
- **Fail:** `Memtest KO` followed by the error count and first failing address

Source: [LiteX BIOS memtest](https://github.com/enjoy-digital/litex/blob/master/litex/soc/software/bios/cmds/cmd_mem.c)

## Pass/Fail Criteria

These are the checks `test_ddr.py` makes on the boot output, line by line:

| Criterion | Pass | Fail |
|-----------|------|------|
| DRAM calibration | The BIOS prints `Switching SDRAM to software control` | That line is not seen, or a line matches `(calibration\|leveling).*(fail\|error)` (case ignored), which ends the test at once |
| Memtest | The BIOS prints `Memtest OK` | The BIOS prints `Memtest KO`; or neither line within the timeout (60 s, `--timeout`); or the BIOS prompt `litex>` with no memtest line |
| Overall result | Both pass: the script prints `RESULT: PASS` and exits 0 | Either fails: it prints the whole boot output, then `RESULT: FAIL`, and exits 1 |

The size the script expects is printed, not checked (Step 2).

## LiteX DRAM Details

### LiteDRAM Library

LiteDRAM handles all aspects of DRAM interfacing:

| Component | Function |
|-----------|----------|
| PHY | Technology-specific I/O interface (Xilinx 7-Series, ECP5, iCE40, etc.) |
| Controller | Manages DRAM protocol (activate, read, write, precharge, refresh) |
| Calibration | Read/write leveling, DQS centering |
| Crossbar | Arbitrates multiple master access to DRAM |
| Bandwidth | Reports DRAM bandwidth via CSR registers |

Source: [LiteDRAM library](https://github.com/enjoy-digital/litedram)

### Build Configuration

Our three DDR SoC scripts (`designs/ddr-memory/gateware/ddr_soc_arty.py`, `ddr_soc_netv2.py`, `ddr_soc_acorn.py`)
add the SDRAM themselves and fix the DRAM chip and rate in code (for example `MT41K128M16(sys_clk_freq, "1:4")` in
`ddr_soc_arty.py`). Their own options are `--variant` and `--sys-clk-freq`. The flags below are LiteX's names: no
file of ours passes them, and whether LiteX's argument parser takes them for these scripts is not in our files.

| Flag | Purpose |
|------|---------|
| `--with-sdram` | Enable SDRAM controller (default for boards with DRAM) |
| `--sdram-module` | Specify DRAM chip model (e.g., `MT41K128M16`) |
| `--sdram-rate` | Data rate: `1:1`, `1:2`, or `1:4` |
| `--sdram-size` | Override detected memory size |

### BIOS Memtest Output Format

We hold no recorded boot output of these designs, so none is shown here. The BIOS's output format is LiteX's. Of
its lines, the host script reads only these:

- `Switching SDRAM to software control`: the BIOS prints it once, at start, before the memtest
  (`verify/src/fpgas_online_verify/boards/netv2.py`);
- a line with `Memtest OK` or `Memtest KO` in it: the script prints that whole line with its verdict;
- the BIOS prompt `litex>`, which means the boot ended without a memtest line.

On the NeTV2 the first line arrives on the Pi's own UART, which keeps nothing while it is closed, so the boot check
opens the port before it loads the design (`verify/src/fpgas_online_verify/listen.py`).

## Board-Specific Details

### Arty A7 — DDR3 (256 MB, 16-bit)

| Parameter | Value |
|-----------|-------|
| DRAM chip | Micron MT41K128M16JT-125 (or equivalent) |
| Capacity | 256 MB (2 Gbit) |
| Data width | 16-bit |
| Clock frequency | 100 MHz (DDR3-800) with Vivado; 75 MHz (DDR3 at 600 MT/s) with openXC7 |
| LiteX target | `digilent_arty` |

Source: [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)

### NeTV2 — DDR3 (512 MB, 32-bit)

| Parameter | Value |
|-----------|-------|
| Capacity | 512 MB |
| Data width | 32-bit (4 byte lanes, [netv2.md](../hardware/netv2.md)) |
| Clock frequency | 50 MHz (DDR3 at 400 MT/s) |
| IO standard | SSTL15_R (Vivado); SSTL15 plus a FASM drive fix with openXC7, see [designs/ddr-memory/README.md](../../designs/ddr-memory/README.md) |
| LiteX target | `kosagi_netv2` |

Source: [NeTV2 FPGA repository](https://github.com/AlphamaxMedia/netv2-fpga)

### ULX3S — SDR SDRAM (32 MB, 16-bit)

| Parameter | Value |
|-----------|-------|
| DRAM type | SDR SDRAM (not DDR) |
| Capacity | 32 MB |
| Data width | 16-bit |
| LiteX target | `radiona_ulx3s` |

Note: SDR SDRAM is simpler than DDR3 — no read/write leveling required.

No ULX3S DDR or SDRAM design exists in this repository: `designs/ddr-memory/` builds the Arty, the NeTV2 and the
Acorn only.

Source: [ULX3S documentation](https://github.com/emard/ulx3s)

## Host-Side Test Script

The host script is `designs/ddr-memory/host/test_ddr.py`. It opens the serial port at 115200 baud (`--baud`),
reads the boot output line by line for up to 60 s (`--timeout`), and judges it as the Pass/Fail table above says.
The FPGA must be loaded after the port is open, or while the UART keeps what arrives (the Arty's FTDI does), because
the calibration line comes once, at start.

How it is run:

```
python3 test_ddr.py --port <serial port> --board arty
python3 test_ddr.py --port <serial port> --board netv2 --timeout 180
```

These are the boot check's own commands (`verify/src/fpgas_online_verify/boards/arty.py` and `netv2.py`); the
NeTV2's longer timeout covers the design's load, which the check starts after the port is open. The test
`test_the_netv2_ddr_and_spi_flash_tests_listen_before_their_designs_are_loaded` in `tests/test_verify_boards.py`
runs the NeTV2 command. The Makefile's `make test-ddr-arty` and `make test-ddr-netv2` run the same script with
`--port /dev/ttyUSB1` and `--port /dev/ttyAMA0`.

## References

- [LiteDRAM library](https://github.com/enjoy-digital/litedram) — DRAM controller, PHY, and calibration
- [LiteX BIOS memtest source](https://github.com/enjoy-digital/litex/blob/master/litex/soc/software/bios/cmds/cmd_mem.c)
- [LiteX SoC builder](https://github.com/enjoy-digital/litex)
- [Arty A7 Reference Manual](https://digilent.com/reference/programmable-logic/arty-a7/reference-manual)
- [NeTV2 FPGA repository](https://github.com/AlphamaxMedia/netv2-fpga)
- [ULX3S documentation](https://github.com/emard/ulx3s)
- [Micron DDR3 SDRAM datasheet](https://www.micron.com/products/dram/ddr3-sdram)
