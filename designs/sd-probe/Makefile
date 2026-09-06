BOARD       ?= netv2
VARIANT     ?= a7-35
TOOLCHAIN   ?= openxc7
PORT        ?= /dev/serial0

include ../../mk/common.mk

.PHONY: gateware gateware-netv2 program-netv2 read unit-test clean

gateware: gateware-$(BOARD)

gateware-netv2:
	$(PYTHON) gateware/sd_probe_netv2.py \
		--variant $(VARIANT) \
		--toolchain $(TOOLCHAIN) \
		--build

# Program (volatile) on the RPi.
program-netv2:
	openFPGALoader --cable libgpiod --pins 27:22:4:17 build/netv2/top.bit

# Read the SD-bus activity over the FPGA UART (needs sudo; stop serial-getty first).
read:
	$(PYTHON) host/read_sd_probe.py --port $(PORT)

# Off-target: host parser tests + migen simulation.
unit-test:
	$(UV) run pytest designs/sd-probe

clean:
	rm -rf build/
