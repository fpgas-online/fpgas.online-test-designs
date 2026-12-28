# UART Echo Test

LiteX SoC with a VexRiscv CPU and UART peripheral. On the Arty A7, NeTV2 and
Acorn the LiteX BIOS provides an interactive console over UART; on the Fomu and
TT FPGA, whose block RAM cannot hold the BIOS, minimal custom firmware
(`designs/_shared/ice40_firmware.py`) prints the identification and echoes every
byte instead. The host test verifies bidirectional serial communication by
sending data and checking the echo.

## Boards

| Script | Board | FPGA |
|--------|-------|------|
| `gateware/uart_soc_arty.py` | Digilent Arty A7 | XC7A35T |
| `gateware/uart_soc_netv2.py` | Kosagi NeTV2 | XC7A35T / XC7A100T |
| `gateware/uart_soc_acorn.py` | SQRL Acorn (CLE-215+/215/101) | XC7A200T / XC7A100T |
| `gateware/uart_soc_fomu.py` | Fomu EVT | iCE40UP5K |
| `gateware/uart_soc_tt.py` | TT FPGA Demo Board | iCE40UP5K |

## Building

```sh
GIT_CEILING_DIRECTORIES="$PWD" uv run python designs/uart/gateware/uart_soc_arty.py --no-ident-version --toolchain openxc7 --build
```

## Testing

```sh
uv run python designs/uart/host/test_uart.py --port /dev/ttyUSB1
```

## Directory Structure

```
uart/
  gateware/     Board-specific LiteX SoC build scripts
  host/         test_uart.py — host-side UART echo test
```
