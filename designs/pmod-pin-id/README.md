# PMOD Pin Identification

Pure gateware design (no CPU) that continuously transmits a pin
identification string over UART on each GPIO pin. Used to verify which
physical pin corresponds to which FPGA I/O by reading the serial output
with a logic analyser or UART adapter.

## Boards

| Script | Board | FPGA |
|--------|-------|------|
| `gateware/pmod_pin_id_arty.py` | Digilent Arty A7 | XC7A35T |
| `gateware/pmod_pin_id_fomu.py` | Fomu EVT | iCE40UP5K |
| `gateware/pmod_pin_id_tt.py` | TT FPGA Demo Board | iCE40UP5K |
| `gateware/pmod_pin_id_acorn.py` | SQRL Acorn | XC7A200T |
| `gateware/pmod_pin_id_netv2.py` | Kosagi NeTV2 | XC7A35T |

The Fomu EVT's design drives its PMOD pins, which reach no pin of the Pi's header the EVT sits on, so it cannot identify anything there ([#202](https://github.com/fpgas-online/fpgas.online-test-designs/issues/202)).

## Wires that share a Pi pin

The Digilent Pmod HAT joins its JA pins 2-4 and JB pins 2-4 on three Pi pins, so two FPGA pins end on each. They send in
turns, and the scanner listens for a whole cycle and expects both names:

| Board | What takes turns | One turn | Cycle |
|-------|------------------|----------|-------|
| TT FPGA | `ui_in[1:3]`, then `uio[1:3]` | 0.4 s | 1.0 s |
| Arty | each Pmod, all eight pins: JA, JB, JC, JD | 0.3 s | 1.6 s |

Nothing is driven for 0.1 s between turns. On the Arty every Pmod has its own turn, so two FPGA pins never drive
one wire, whichever Pmod is cabled to which HAT connector, and whichever way round the ribbon is.

## Building

```sh
uv run python designs/pmod-pin-id/gateware/pmod_pin_id_arty.py --toolchain openxc7 --build
```

## Testing

```sh
uv run python designs/pmod-pin-id/host/identify_pmod_pins.py --board arty
```

## Key Files

- `gateware/pmod_pin_id.py` — Shared pin identification gateware module

## Directory Structure

```
pmod-pin-id/
  gateware/
    pmod_pin_id.py          Shared pin ID gateware module
    pmod_pin_id_arty.py     Board-specific build scripts
    ...
  host/
    identify_pmod_pins.py   Host-side pin identification reader
```
