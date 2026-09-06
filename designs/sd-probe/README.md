# SD-bus Activity Probe

Pure gateware design (no CPU) that watches the NeTV2's FPGA SD-card bus lines
(CLK, CMD, DAT0-3) and reports the per-line **edge activity** over the FPGA
UART. Used to find which NeTV2 in a pool has an SD card — or an external device
such as a Raspberry Pi's SD interface — cabled into its SD slot: the board
whose SD bus is being driven shows activity; empty slots sit idle-high and
quiet.

The SD card is wired to the FPGA, not the Raspberry Pi, so it can only be seen
through the FPGA. There is no card-detect line to the FPGA (detection on the
NeTV2 is via CD/DAT3), so this probe measures bus activity directly.

## Boards

| Script | Board | FPGA |
|--------|-------|------|
| `gateware/sd_probe_netv2.py` | Kosagi NeTV2 | XC7A35T / XC7A100T |

## Building

```sh
uv run python designs/sd-probe/gateware/sd_probe_netv2.py --variant a7-35 --toolchain openxc7 --build
```

## Reading

On the RPi (stop `serial-getty@ttyAMA0` first; the port needs sudo):

```sh
sudo python3 host/read_sd_probe.py --port /dev/serial0 --seconds 4
```

It prints the peak per-line edge counts, the line levels, and an
ACTIVE/quiet verdict. Run it on each board and compare: the cabled board is
the ACTIVE one.

Off-target tests (host parser + migen simulation of the whole chain):

```sh
uv run pytest designs/sd-probe
```

## Frame format

The FPGA transmits, once per ~0.5 s window, a 9-byte frame at 115200 baud:

```
0x55 0xAA <clk> <cmd> <dat0> <dat1> <dat2> <dat3> <levels>
```

Each `<line>` byte is a saturating (0-255) count of edges seen on that SD line
during the window; `<levels>` is a bitmask of the current line levels
(bit0=clk .. bit5=dat3).

## Key Files

- `gateware/sd_probe.py` — board-agnostic core (edge counters + UART reporter), simulatable
- `gateware/sd_probe_netv2.py` — NeTV2 build script (SD pins from the platform, UART on E14)
- `gateware/test_sd_probe_sim.py` — migen simulation decoded with the real host parser
- `host/read_sd_probe.py` — host-side reader and verdict
- `host/test_read_sd_probe.py` — parser/verdict unit tests
