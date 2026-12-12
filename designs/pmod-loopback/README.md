# PMOD GPIO Loopback

Pure gateware design (no CPU) that inverts signals between paired GPIO
pins. The host test drives one pin of each pair and reads back the
inverted value on the other, verifying physical connectivity.

## Boards

| Script | Board | FPGA | Pins |
|--------|-------|------|------|
| `gateware/gpio_loopback_arty.py` | Digilent Arty A7 | XC7A35T | PMOD A/B, pins 1 and 7-10 |
| `gateware/gpio_loopback_netv2.py` | Kosagi NeTV2 | XC7A35T | UART header pins |
| `gateware/gpio_loopback_tt.py` | TT FPGA Demo Board | iCE40UP5K | PMOD pins |
| `gateware/gpio_loopback_acorn.py` | SQRL Acorn | XC7A200T | P2 header |

On the Arty, pins 2-4 are left out: the Pi's Pmod HAT joins JA2-4 to JB2-4, so the design would drive its own input there. The [wiring test](../pmod-pin-id/README.md) covers them.

The Fomu EVT has no loopback: its Pmod pads reach no pin of the Pi's header. `fpgas-fomu-debug test pmod-pin-id` tests the lines of its header instead ([pin identification](../pmod-pin-id/README.md)).

## Building

```sh
uv run python designs/pmod-loopback/gateware/gpio_loopback_arty.py --toolchain openxc7 --build
```

## Testing

```sh
uv run python designs/pmod-loopback/host/test_pmod_loopback.py --board arty
```

## Directory Structure

```
pmod-loopback/
  gateware/     Board-specific GPIO loopback gateware (no CPU)
  host/         test_pmod_loopback.py — RPi GPIO loopback verification
```
