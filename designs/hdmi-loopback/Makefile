BOARD       ?= netv2
VARIANT     ?= a7-35
TOOLCHAIN   ?= openxc7
PORT        ?= /dev/ttyAMA0

include ../../mk/common.mk

.PHONY: gateware gateware-netv2 \
        program-netv2 \
        test test-netv2 unit-test \
        clean

# -- Gateware builds ----------------------------------------------------------

gateware: gateware-$(BOARD)

gateware-netv2:
	$(PYTHON) gateware/hdmi_loopback_netv2.py \
		--variant $(VARIANT) \
		--toolchain $(TOOLCHAIN) \
		--build

# -- Program (volatile, on the RPi) --------------------------------------------

program-netv2:
	openFPGALoader --cable libgpiod --pins 27:22:4:17 build/netv2/top.bit

# -- Tests ---------------------------------------------------------------------

# Hardware test: trace the HDMI out -> in cabling over the RPi UART.
test: test-$(BOARD)

test-netv2:
	$(PYTHON) host/trace_hdmi_loopback.py --port $(PORT)

# Off-target tests: host parser/verdict logic and migen simulation of the core.
unit-test:
	$(UV) run pytest designs/hdmi-loopback

# -- Cleanup -------------------------------------------------------------------

clean:
	rm -rf build/
