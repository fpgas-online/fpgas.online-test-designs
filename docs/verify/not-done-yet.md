# fpgas-verify: not done yet

You want to know what the check does not do yet, of what [verify-goals.md](../verify-goals.md) asks for.
Every fpgas-verify page is listed in [fpgas-verify](../verify.md).

## Not done yet

What [verify-goals.md](../verify-goals.md) asks for that the check does not do yet:

* The Arty, NeTV2, Fomu and TT FPGA are checked with the single-function test designs, loaded one at a time,
  not with the full test design.
* `wiring` checks each Pmod pin in one direction only, FPGA to Pi.
* What `wiring` cannot tell on an Arty or a TT FPGA board: the JA wire and the JB wire of the same number (2, 3 or 4)
  swapped with each other. The HAT joins those two wires on one Pi pin, so the Pi hears the same two pin
  numbers either way. Every other miswiring of the three ribbons changes what some Pi pin hears.
* The Acorn's PCIe transfer rate is not measured, nor the Arty's and NeTV2's Ethernet bandwidth. Their `ddr` test
  prints the read and write speed that the LiteX BIOS measures, and does not judge it.
* The Arty's and NeTV2's flash is fingerprinted (a sha256 of its boot image region) and compared only with the
  last run's, not checked against a golden full test design.
* Only the Acorn's flash can be written with its golden images (`fpgas-acorn-flash write`).
* The TT's flash IDs are not read (the Fomu's are, over its header; the Arty's and NeTV2's through
  openFPGALoader's SPI-over-JTAG bridge): its [identity](../identity.md) has what finding the board gives, and
  what rpi-hwid reads.
* Nothing is compared with the site's records.
* rpi-hwid refuses the Arty's and NeTV2's labels when openFPGALoader knows no unique ID command for their flash
  part (`flash_uid_state` `none` with no `flash_uid_note`), or reads it blank; `--identify` exits 1 for them
  then, naming `flash_uid_note` or `flash_uid_state`.
