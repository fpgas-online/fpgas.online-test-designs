# HDMI Loopback Tracing

Pure gateware design (no CPU) that traces which NeTV2 HDMI output is cabled
to which HDMI input. Every HDMI output TMDS pair continuously transmits its
own FPGA ball name (e.g. `W19`) as 1200-baud UART; a reporter forwards what
each HDMI input pair receives to the RPi UART, so the host can decode the
mapping and the pair polarity. Same "clock out the pin names" idea as
[pmod-pin-id](../pmod-pin-id/), applied to differential HDMI pairs and
decoded on the host instead of on GPIOs.

## Boards

| Script | Board | FPGA |
|--------|-------|------|
| `gateware/hdmi_loopback_netv2.py` | Kosagi NeTV2 | XC7A35T / XC7A100T |

## Building

```sh
uv run python designs/hdmi-loopback/gateware/hdmi_loopback_netv2.py --variant a7-35 --toolchain openxc7 --build
```

## Testing

On the RPi (UART console stopped first, see [docs/tests/hdmi-loopback.md](../../docs/tests/hdmi-loopback.md)):

```sh
python3 host/trace_hdmi_loopback.py --port /dev/ttyAMA0                 # PASS iff every connection is complete and straight
python3 host/trace_hdmi_loopback.py --port /dev/ttyAMA0 --expect out0:in0 --expect out1:in1
python3 host/trace_hdmi_loopback.py --port /dev/ttyAMA0 --discover      # just print the mapping
```

Off-target (parser tests and migen simulation of the whole chain):

```sh
uv run --extra build --with pytest pytest designs/hdmi-loopback
```

## Key Files

- `gateware/hdmi_loopback.py` — board-agnostic core: identifiers on every output, script-ROM reporter/forwarder
- `gateware/hdmi_loopback_netv2.py` — NeTV2 top: pairs and `Inverted()` flags read from the platform file, OBUFDS/IBUFDS, HPD sense pins
- `gateware/test_hdmi_loopback_sim.py` — migen simulation, decoded with the real host parser
- `host/trace_hdmi_loopback.py` — host-side scan reader and wiring verdict
- `host/test_trace_hdmi_loopback.py` — parser/verdict unit tests

## Directory Structure

```
hdmi-loopback/
  gateware/
    hdmi_loopback.py             Core (simulatable)
    hdmi_loopback_netv2.py       NeTV2 build script
    test_hdmi_loopback_sim.py    Simulation test
  host/
    trace_hdmi_loopback.py       Host-side tracer
    test_trace_hdmi_loopback.py  Unit tests
```
