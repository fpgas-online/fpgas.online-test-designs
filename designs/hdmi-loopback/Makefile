BOARD       ?= netv2
VARIANT     ?= a7-35
TOOLCHAIN   ?= openxc7
PORT        ?= /dev/ttyAMA0
EXPECT      ?=

include ../../mk/common.mk
include ../../mk/three-flows.mk

NETV2_VARIANTS := a7-35 a7-100

$(eval $(call flow_rules,netv2,hdmi_loopback_netv2.py,$(NETV2_VARIANTS)))

.PHONY: gateware gateware-netv2 test test-netv2 clean

gateware: gateware-$(BOARD)

gateware-netv2:
	$(PYTHON) gateware/hdmi_loopback_netv2.py --variant $(VARIANT) --toolchain $(TOOLCHAIN) --build

# Trace the HDMI cabling over the Raspberry Pi's UART (the design is already loaded). EXPECT names the cables that are
# fitted, e.g. EXPECT="out0:in0 out1:in1"; without it the cabling is printed and not judged.
test: test-$(BOARD)

test-netv2:
	$(PYTHON) host/trace_hdmi_loopback.py --port $(PORT) $(if $(EXPECT),$(addprefix --expect ,$(EXPECT)),--discover)

clean:
	rm -rf build/
