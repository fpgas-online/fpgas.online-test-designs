# fpgas-verify: the Tiny Tapeout demo boards

You have a Tiny Tapeout demo board and want to know how the check tells which board it is, what it leaves
running, what its `sdk` and `wiring` tests judge, and how its identity is read.
Every fpgas-verify page is listed in [fpgas-verify](../verify.md).

## The TT FPGA check at boot

The check finds the board by its Raspberry Pi microcontroller on USB (`2e8a:0005` or `2e8a:000f`, MicroPython's
serial port). That does not say whether the demo board carries the FPGA breakout or a Tiny Tapeout chip. So the
check asks the board itself, and loads a design only into a board that said it is an FPGA board
([Which Tiny Tapeout board it is](#which-tiny-tapeout-board-it-is)).

Before the first test, while it holds `/dev/ttyACM0`:

1. The check reads whether the board's `main.py` is still the SDK's own (`tt_main_py.py`, with or without
   rpi-hwid). A changed one is an `error`.
2. It starts the board's SDK (`tt_sdk_start.py`:
   [The firmware on a Tiny Tapeout FPGA demo board](https://docs.fpgas.online/en/latest/boards/tt-fpga/overview/firmware.html)).
3. It runs `rpi-hwid tinytapeout --json --no-stop-service`. rpi-hwid asks the Tiny Tapeout SDK on the
   demo board which microcontroller, chip, demo board and SDK release this is. The answer goes into the board's
   identity, for rpi-hwid's Tiny Tapeout label ([TT FPGA identity](#tt-fpga-identity),
   [Tiny Tapeout fields](../identity.md#tiny-tapeout-fields)).

Starting the SDK and asking rpi-hwid (steps 2 and 3) run only when [rpi-hwid](https://github.com/mithro/rpi-hwid) is installed (`python3-rpi-hwid`,
which `fpgas-online-verify` suggests, from rpi-hwid's own apt repository). Without rpi-hwid the board cannot be
asked which Tiny Tapeout board it is: the check is an `error` and nothing is loaded.

Then the tests of an FPGA board, in this order:

1. [The `sdk` test](#the-sdk-test) judges what the board said, on every board. It loads nothing.
2. [The `dip-switches` test](#the-dip-switches): a switch that is on fails the board.
3. The `wiring` test: the check loads the PMOD pin identification design and checks the PMOD HAT cabling against
   the expected map (ui_in on HAT JA, uio on JB, uo_out on JC:
   [Tiny Tapeout FPGA demo board pin mapping](https://docs.fpgas.online/en/latest/boards/tt-fpga/overview/pin-mapping.html)). A miswired HAT fails the board.
4. The `uart` test: the check loads the UART test design through the microcontroller (`openFPGALoader -b tt_fpga`),
   and runs its host test through the UART bridge on `/dev/ttyACM0`.
5. [The `spram` test](#the-spram-test): the same way, the SPRAM test design, which writes and reads back the
   iCE40's 128 KB of SPRAM. A word that does not read back fails the board.
6. When the tests are done it streams one more design, which moves the seven-segment display and is left running
   ([what the TT FPGA is left running](#what-the-tt-fpga-is-left-running)). If that load fails the board still
   passes, with a warning in the report.

The DIP-switch, `wiring`, `uart` and `spram` tests and the design left running (steps 2 to 6) are for an FPGA
board. A board with a Tiny Tapeout chip runs `sdk` and then
[the wiring test](#the-wiring-test) of its three Pmod ribbons. Nothing is loaded into it.

What the check does not do, and why:

- Nothing is written to the demo board. For every load the microcontroller reads the bitstream from the Pi over
  the serial link ([Programming a Tiny Tapeout FPGA demo board](https://docs.fpgas.online/en/latest/boards/tt-fpga/overview/programming.html)).
- There is no SPI flash test: the breakout has no flash. So what `changed` compares is the board's USB serial
  number.
- Only the PMOD loopback test is left to `fpgas-tt-fpga-debug`.

`mpremote` is `micropython-mpremote` in trixie, but only in bookworm-backports for bookworm. Without it the check
reports an `error`.

## Which Tiny Tapeout board it is

The same demo board carries an FPGA breakout or a Tiny Tapeout chip, and its microcontroller looks the same on
USB either way. An FPGA board has an RP2350. A chip board has an RP2040 (TT08 and earlier) or an RP2350 (TT09 and
later, and the TTGF shuttles). Both microcontrollers read `2e8a:0005`.

So the check never guesses: finding the board gives no variant (`fpga-board-found` carries `variant` `-`). The variant
is the board's own word, read once the check holds its port ([below](#tt-fpga-identity)) and before any design is
chosen.

| The board says (rpi-hwid's `chip`) | Variant | What the check does |
|---|---|---|
| `fpga` | `tt-fpga` | runs [`sdk`](#the-sdk-test), then loads and runs [`dip-switches`](#the-dip-switches), `wiring`, `uart` and [`spram`](#the-spram-test) |
| `asic`, and a shuttle | `tt-asic` | runs [`sdk`](#the-sdk-test), then [`wiring`](#the-wiring-test) (its three Pmod ribbons); nothing is loaded, and the board is put back as its SDK had it |
| nothing usable: rpi-hwid is not installed, could not read the board, or gave no shuttle for a chip | none | nothing is loaded and no test runs: the result is `error`, and the reason says what could not be read |
| (an RP2 in its USB boot loader, `2e8a:0003`) | none | `fail`: `a Raspberry Pi RP2 is on USB but is not running the Tiny Tapeout firmware` |

* The check has one port for a demo board (`/dev/ttyACM0`). With two such RP2 boards on one Pi it cannot tell
  which board that port is, so each is an `error` (`2 Raspberry Pi RP2 boards that can be Tiny Tapeout demo
  boards are on this Pi's USB, …`): none is asked what it is and nothing is loaded.
* Other Raspberry Pi USB products (a debug probe, say) are not Tiny Tapeout boards and are not looked at.
* `--variant tt-fpga` does not override the board: asked for on a board that says otherwise, it is an `error`.
  `fpgas-tt-fpga-debug program` and `test` are for use by hand: they do not ask the board, so they need
  `--variant tt-fpga` said out loud, and load what they are told to.
* A board whose `main.py` is not the one the check knows is not asked at all (the check will not run a
  `main.py` it does not know), so it has no variant. The check knows the `main.py` of every SDK release from
  1.0.0 to 3.1.1 (`tt_main_py.py`).
* Two boards are found but cannot say who they are. A TT04 chip cannot be read by its SDK (2.0.x reports its
  shuttle as `unknown`), so a TT04 board is the `error` of the third row, unless the board's own `config.ini`
  names the shuttle (`force_shuttle`); the check never writes that file. And rpi-hwid looks at `2e8a:0005`
  only, so a board showing `2e8a:000f` cannot be asked.
* A board that says `asic` is still a `tt-asic` when it named no demo board or microcontroller (an FPGA board
  that named neither is an `error`); a chip board that named no microcontroller then fails the `sdk` test.
* `variant` in the report, in `fpga-board-identified` and in `fpga-verified` is the decided one; it is absent
  when the board did not say.

## The DIP switches

The demo board has eight DIP switches on the design's inputs, `ui_in`: switch 1 on `ui_in[0]` to switch 8 on
`ui_in[7]`. A switch that is on ties its line to 3.3 V through 1 kΩ (Tiny Tapeout's
[demo board schematic](https://github.com/TinyTapeout/tt-demo-pcb)). The check drives and reads `ui_in` from
the Pi and from the board's microcontroller, so it needs every switch off, as Tiny Tapeout's own guides say.
The `dip-switches` test checks it, before any other test loads a design
([fpgas.online-test-designs issue 166: a DIP switch left on pulls its `ui_in` line to 3.3 V and can make the
wiring tests misread](https://github.com/fpgas-online/fpgas.online-test-designs/issues/166)).

* **Set every DIP switch off.** A switch that is on fails the board, named:
  `dip-switches fail: switch 4 is on: set all DIP switches off`.
* The board's microcontroller reads the switches, over its REPL and in its memory only: nothing is written to
  the board. For each line it drives the pin low for a moment, then reads it as an input with its pull-down,
  so a switch that is on reads high and one that is off reads low.
* Nothing else may hold the lines while they are read. So the check first streams
  [`tt-display`](../../designs/tt-display/README.md), with the microcontroller's own pins left high-impedance: it drives only `uo_out`, and leaves
  `ui_in` and `uio` undriven with the FPGA's pull-up off. The Pi's eight GPIOs on HAT JA are made inputs with
  their pull-down for the read, and are then put back as they were (with `pinctrl`). JA pins 2 to 4 are also
  JB's, `uio[1]` to `uio[3]`: for switches 2 to 4 the board's microcontroller sets its `uio[1]` to `uio[3]`
  pins the same way as the `ui_in` pin it reads.
* The test is an `error`, not a `fail`, when it could not make the read:
  * the board did not answer (`the DIP switches could not be read from the board …`);
  * `pinctrl` could not set the Pi's GPIOs, or cannot read their pull (a Pi 3 and older), so they could not
    be put back;
  * the Pi's GPIOs could not be put back afterwards (the reason says so, after the switches' result).
  * the check was stopped during the read (the Pi's GPIOs are put back first).
* A load of `tt-display` that fails is a `fail` of this test (`loading it failed (exit N)`), as for any test.
  A `tt-display` file that is damaged or missing in the bitstreams package makes the test an `error`: the
  switches cannot be read without it.

## What the TT FPGA is left running

The check of an FPGA board ends by streaming one more design, [`tt-display`](../../designs/tt-display/README.md),
so that the board's seven-segment display moves and the board looks alive on its camera
([fpgas.online-test-designs issue 139: the Tiny Tapeout boot check leaves the display
still](https://github.com/fpgas-online/fpgas.online-test-designs/issues/139)): one segment runs round the
ring, the middle segment changes at each lap, the dot blinks once a second. It is not a test, and nothing
reads it.

* It is loaded last, after every test (also after a failed one, and after single tests named with `--test`),
  and nothing is done to the board after it. Like every load it is streamed: nothing is stored on the board.
* It runs from the FPGA's own oscillator and drives only `uo_out`, so it needs nothing from the board's
  microcontroller once it is loaded: no clock, no reset, no input.
* The report says so: `left_running` (`design`, `bitstream`) on the board, a `left running:` line in the
  summary, `board0_left_running` in `fpga-verified`.
* **A load of it that fails does not fail the board**: the board was tested before it, and the design is for
  the camera. It is said, though: `warnings` on the board in the report (`the display design, which the check
  leaves running, could not be loaded (…): the board is left as its last test left it`), a `WARNING:` line in
  the summary, and `board0_warnings` in `fpga-verified`.
* **How long it lasts**: until the board's own SDK next starts, which happens when a visitor's Commander
  connects or a design is run from the site. The SDK then loads its own default project
  (`tt_um_factory_test`), which on an FPGA board shows a still pattern. What the display shows after that is
  the SDK's and the site bridge's, not the check's.
* A board with a Tiny Tapeout chip is not given it: the design is an FPGA bitstream, and goes only to a board
  that said it carries the FPGA. Such a board is left as its SDK had it, put back from memory after
  [the wiring test](#the-wiring-test).

## The `spram` test

The FPGA breakout has no flash and no DRAM. Its memory is the iCE40UP5K's own 128 KB of SPRAM: four `SB_SPRAM256KA` of 16K × 16 bits. As the SoC uses them (`designs/_shared/up5k_spram.py`, 32 bits wide: LiteX's `Up5kSPRAM` layout, with its bank select fixed), each 32-bit word is two of them side by side, bytes 0 and 1 in one and 2 and 3 in the other, and the byte address's bit 16 chooses one of two such pairs: two banks of 64 KB.
- The test design is the UART test's SoC with other firmware in its ROM. That firmware keeps every value in
  registers, so nothing but the test touches the SPRAM.
- Its host script, `test_spram.py`, runs through the UART bridge as `uart`'s does. It sends a byte. On that
  byte the firmware:
  1. writes to every word a pattern holding the word's own address, and reads every word back;
  2. does the same with the inverse of the pattern, so that every bit of every word has held a 0 and a 1;
  3. at the start of each bank, stores one byte into each of a word's four bytes, and checks that only that
     byte changed (each SPRAM's write masks).
- It answers with one line, which the script turns into the test's result:

| The script's last line | Result |
|---|---|
| `SPRAM: all 128 KB written and read back twice, each byte lane's write mask checked` | `pass` |
| `SPRAM: FAIL at 0x<address> read 0x<word> expected 0x<word>`: the first word that did not read back | `fail`, with that line as the reason |
| `SPRAM: no answer from the SPRAM test design in 15 s: nothing was tested`, or `SPRAM: could not open <port>: …` | `error` |

The design's page has the details: `designs/spram/README.md`
([fpgas.online-test-designs #343](https://github.com/fpgas-online/fpgas.online-test-designs/issues/343)).

## The `sdk` test

The first test of every Tiny Tapeout board
([fpgas.online-test-designs issue 132: a healthy Tiny Tapeout chip board cannot pass the boot
check](https://github.com/fpgas-online/fpgas.online-test-designs/issues/132)). It loads nothing and asks the
board nothing more: it judges what the board said when it was asked what it is. The chip, the shuttle, its
die, the microcontroller and the SDK release must be a combination the SDK's releases support, since an SDK that
does not know the board's chip cannot select a project on it (the die counts because two dies carry the name
`ttgf0p2`):

| The board carries | Microcontroller | SDK release |
|---|---|---|
| the FPGA breakout | RP2350 | 3.1.x |
| a TT03p5 chip | RP2040 | 1.2.x |
| a TT04, TT05, TT06, TT07 or TT08 chip | RP2040 | 2.0.x |
| a TT09, TTSKY25b or TTGF0p2 chip | RP2350 | 3.0.x or 3.1.x |
| a TTGF0p3 chip | RP2350 | 3.1.x |

* Anything else fails the test, with what the board said: `a tt06 chip needs SDK 2.0.x on an RP2040, and the
  board runs SDK 1.2.2 on an RP2040`. A shuttle with no row fails as `no SDK release is recorded as supporting
  a tt10 chip`. The table is `SDK_SUPPORTED` in `boards/tt_fpga.py`.
* Two different dies have the shuttle name `ttgf0p2` in their ROM: Tiny Tapeout GF 0.2, and its variant with power
  gating and split I/O supplies. The commit in the ROM tells them apart (`DIES` in `boards/tt_fpga.py`): `7416232b`
  is the first, `ff701baa` the variant, named `ttgf0p2-powergate` here and in the identity's `tinytapeout_die`. The
  variant has no row in the table, since no SDK release is known to drive it, so it fails. A `ttgf0p2` chip with any
  other commit fails too, with the commit it gave.
* Together with the `main.py` read (the board's `main.py` is that release's own) and the SDK having started,
  a pass means: the board answers, says what it is, and what it says is a combination the SDK's releases
  support. It compares what the board said with a table; it measures nothing on the chip.
* An FPGA board on a release line the table does not name (3.0.x, or a later 3.2.x) fails `sdk`. Its designs are
  still loaded and tested, and the board's result is `fail`.
* **What it does not test**: the chip itself, and the Pmod cabling between the demo board and the Pi. The
  cabling is the next test's: [`wiring`](#the-wiring-test) on a board with a Tiny Tapeout chip, `wiring` on
  the FPGA board.

## The wiring test

**On a Pi with no Pmod HAT, `wiring` is not run**, on an FPGA board or a chip board: the three ribbons go to that
HAT, so without it there is nothing to test. The report then has `wiring` under `not_applicable` with the reason
(`this Pi has no Pmod HAT (it has no HAT), so the board has no ribbons to the Pi to test: USB only`), the board
is judged on its other tests, and it is reached over USB only.

* What the Pi's HAT is comes from the Pi's device tree (`/proc/device-tree/hat/product`), which the Pi's firmware
  fills in from the HAT's ID EEPROM when the Pi starts. A product name with `Pmod` in it is a Pmod HAT.
* A Pi with another HAT has no Pmod HAT either, and the reason names the HAT it has.
* Where the HAT is not known (no device tree, or a `hat` node with no product name), `wiring` runs.
* **A Pmod HAT whose ID EEPROM the firmware could not read looks like no HAT**, so its ribbons are not tested.
  The `found` entry of the report says what was read (`pi_hat`).
* The report also has a warning (`wiring not tested: this Pi has no Pmod HAT …`). The fleet event carries the
  reason as `board<i>_not_applicable_wiring` ([the planned-tests fields](fleet.md#the-planned-tests-fields)).
* On an FPGA board, `--test wiring` runs the pin-ID scan whatever the HAT. A chip board's `wiring` runs only in
  the whole check, so it cannot be asked for by name.

The `wiring` test of a board with a Tiny Tapeout chip (`tt-asic`) checks the three ribbon cables between the demo
board's Pmod connectors and the Pi's Pmod HAT, wire by wire. It loads nothing: the board's microcontroller and
the chip's own factory-test project make the signals
([fpgas.online-test-designs issue 132: a healthy Tiny Tapeout chip board cannot pass the boot
check](https://github.com/fpgas-online/fpgas.online-test-designs/issues/132), first written as
[PR #15](https://github.com/fpgas-online/fpgas.online-test-designs/pull/15)). The cabling it expects is the one the
FPGA board's `wiring` expects too:

* the demo board's `ui_in` Pmod to HAT **JA**, its `uio` Pmod to HAT **JB**, its `uo_out` Pmod to HAT **JC**;
* pin for pin: Pmod pin 1 to HAT pin 1, and so on (Pmod pins 1 to 4 and 7 to 10 carry bits 0 to 7).

A wire that is wrong fails the board, named by its ribbon, its signal and its pins. "Pmod pin" is the pin of the
Pmod connector, the same number at the demo board's end and at the HAT's; "HAT JA pin 3" is pin 3 of the HAT's
JA connector:

* `wiring fail: the ui_in ribbon (to HAT JA): ui_in[5] (Pmod pin 8) did not reach HAT JA pin 8`
* `wiring fail: the ui_in ribbon (to HAT JA): ui_in[4] (Pmod pin 7) did not reach HAT JA pin 7: it reached HAT JA pin 8; …`
* `wiring fail: the uo_out ribbon (to HAT JC): none of its signals reached the Pi (not plugged in, or broken)`
* `wiring fail: the uio and uo_out ribbons are on each other's HAT ports (JC and JB): swap them`
* `wiring fail: these ribbons are plugged in turned round and one position over (ui_in on HAT JC (it goes on JA), …): Pmod pin n arrives on HAT pin 12-n, and Pmod pins 1 and 7 are on the HAT's ground; plug each in the right way round, Pmod pin 1 to HAT pin 1`
* `wiring fail: the ui_in ribbon (to HAT JA): ui_in[4] (Pmod pin 7) is held high on the demo board (a DIP switch that is on? set all DIP switches off)`

A ribbon names up to two of its faults, and counts the rest (`; and 3 more`). When a ribbon is wholly elsewhere
(another port, turned round, not plugged in) only that is said: the single-wire faults around it follow
from it. What to do: seat the ribbon named, move it to its port, or turn it the right way round (Pmod pin 1 to HAT
pin 1); for a line held high, set all the DIP switches off. Then run the check again.

A `uo_out` line shorted to ground is said as that (`that line is held low: a short to ground?`), and a `uo_out`
bit that reads one level whatever its `uio` is set to is taken as held, not as the chip's fault.

When the readings fit no single fault (an open wire, two crossed wires, one ribbon elsewhere, one held bit), the
test does not guess which wire is wrong. That is most often a short between two neighbouring wires of a ribbon.
It names the ribbon to look at and the HAT pins it saw joined, and the `READINGS:` lines under it give what each
signal reached and should have reached:

* `wiring fail: the readings fit no single open wire, swapped or turned ribbon: a short between neighbouring wires is likely; look at the uio ribbon (to HAT JB) for bridged pins (HAT JA/JB pin 2 and HAT JB pin 7 read as one)`

How it tests:

* **Our code writes nothing to the board.** The demo board's microcontroller runs a small command server in its
  memory, sent over its raw REPL in pieces of under 3 kB: each piece must fit in one free block of the little heap
  the SDK leaves. It never imports or builds the SDK (it needs the SDK's own `tt`, which the check's
  identification start made). Through the SDK it selects the chip's `tt_um_factory_test` project, which copies
  `uio` to `uo_out` while `ui_in[0]` is low (a TT03p5 chip's is called `tt_um_test`, with the same logic). It resets the project, and confirms the copying on the board before
  relying on it. The microcontroller then drives each `ui_in` and `uio` signal in turn while the Pi reads all 21 HAT lines. A swapped,
  an open and a shorted wire each show as that. The `uio` walk reaches `uo_out` through the chip, which tests the
  `uo_out` ribbon. The microcontroller also sends each signal's name at 1200 baud. The Pi decodes it on every
  line, as `wiring` does on the FPGA board.
* **Only one party drives a net.** A `ui_in` line that something holds (a DIP switch that is on, or a chip output
  a wrong ribbon joins to it) is never driven: it fails the board, named. A factory test that does not confirm
  stops the test before the walks. HAT pins JA2 to JA4 and JB2 to JB4 are the same three Pi GPIOs (10, 9, 11), so
  `ui_in[1..3]` and `uio[1..3]` share them: while one of a pair is driven, the other is an input. A second
  walk finds which port each ribbon is on: the Pi pulls each line up in turn, and the microcontroller reads which of
  its pins follows. The chip's copies do not enter it.
* Only the signal under test is driven, and every other one is an input then (only `ui_in[0]` stays low, as the
  factory test needs). So a short between two wires shows as one following the other, never as two of the
  microcontroller's pins driving against each other. The name round (pin-id) runs only when the walks found no short.
* `uio[6:7]` are on HAT JB9/JB10, the Pi's GPIO3/2, which carry the Pi's fixed 1.8 kOhm I2C pull-ups: no probe can
  see past those. They are driven only when all of these hold:
  * the rest of the `uio` ribbon was found in place;
  * the reverse walk reached neither of them;
  * the pull probe found them held high (by the Pi's pull-ups, not a short to ground);
  * neither followed another `uio` bit's walk (a chip output on its line).

  They are then driven together, at one level, so the chip's copy of either can only agree with them. On an RP2040 one register write
  switches both. On an RP2350 they are in two registers, so both are inputs while the level changes; that drive has
  no measured run ([fpgas.online-test-designs issue 383: the RP2350 parts of the tt-asic wiring test have not been
  measured](https://github.com/fpgas-online/fpgas.online-test-designs/issues/383)). The two send no names.
* Every set of readings must agree the first time: a line that changes while nothing is switching fails the
  test, named (a loose contact), with no retry.
* On the Pi, for the test only: the serial getty is stopped and SysRq is off (the console's GPIO14/15 are HAT
  JC2/JC3), and the SPI drivers are unloaded (they hold GPIO7 to 11) and loaded again afterwards. Every HAT GPIO's
  function, pull and output level is read with `pinctrl` first, set back afterwards, and read back. A Pi 3 cannot
  read back its pulls, so there each line's pull is set to a known one: the pull the running device tree gives
  that pin (an enabled node's pin group with `brcm,pull`, such as the UART's on GPIO14/15), else the chip's
  power-on default (GPIO0 to 8 pulled up, GPIO9 to 27 pulled down: Broadcom's *BCM2835 ARM Peripherals*, table
  6-31). The test's `PULLS:` line says which pull each line was given, and why.
* One line is not set back: GPIO14, the transmit pin of the Pi's header UART, stays an input, and a `CONSOLE:` line
  says so. It is HAT JC2, the line of the chip's `uo_out[1]`, which the chip drives all the time, so as a UART pin it
  would be a second output on that wire
  ([fpgas.online-test-designs issue 186: on chip boards the Pi's console TX and a chip output drive the same
  line](https://github.com/fpgas-online/fpgas.online-test-designs/issues/186)). Nothing in fpgas.online's
  Pi root uses that UART on a chip board's Pi: the Pi's own console is not on it. From the Pi's start until this test the two do drive the same wire.
* **Afterwards the board is put back from its memory**, with no reset: the SDK's mode, the project it had
  enabled (enabled again and reset; none, if none was), and its project clock, as the command server read them before the test.
  The SDK's own one-line description of the board (`<DemoBoard in ASIC_RP_CONTROL, auto-clocking @ 10 tt07
  project 'tt_um_factory_test (1) @ '>`) must then read as it did; the `RESTORE:` line shows it. When it does
  not, or the test stopped part way, the test is an `error` and starts the board's SDK again by a soft reset
  (`tt_sdk_start.py`), so the board is never left in the command server; the `FALLBACK:` line says so. The
  board's own `main.py` rewrites its `boot.log` when it starts: on the good path that happens once per boot
  check, at the identification start, and not again.
* The test stops itself after 90 s (`--time-limit`) and puts everything back (up to 130 s, every step bounded, and 75 s more for the
  fallback); the boot check's own limit, 300 s, which kills it, is beyond all of that.
* A board whose microcontroller has too little heap for a piece is an `error` that says which piece and how much
  heap was free before it.
* The chip's factory test is enabled with the SDK's `config.ini` turned off (`apply_configs`): applied, it would
  set `ui_in = 1` and a 10 Hz clock, and the chip would drive its counter onto `uio[1:3]`, which the HAT joins to
  `ui_in[1:3]`. The restore turns it on again, as the board had it. The board as it starts drives those three nets
  from both ends: [fpgas.online-test-designs issue 181: on chip boards two drivers share three nets from
  power-on](https://github.com/fpgas-online/fpgas.online-test-designs/issues/181).

The test is an `error`, not a `fail`, when it could not make its reading, and stops there:

* the board did not answer its raw REPL;
* the board's SDK is not running (no `tt` object), or could not select the test project;
* `the loopback cannot be confirmed`: fewer than two `uio` bits float, or fewer than two `uo_out` bits followed their
  `uio` bit (a ribbon on another port or turned round, or the chip);
* the board's microcontroller has too little heap free with the command server loaded (`RP2 heap too low: N bytes
  free …`);
* the test has no pin map for the board's microcontroller, or the board is an RP2350 one that is not a TTDBv3. The
  test is then not run, and no pin is driven;
* gpiod or `pinctrl` is missing, or could not read the HAT GPIOs;
* the test was stopped or reached its own time limit (the Pi is put back first);
* the test failed in a way it does not know (the exception is named);
* what it changed on the Pi or the board was not put back (the reason says what).

It is not run when the `sdk` test failed (`wiring not run: it needs sdk to pass first`): an SDK release that is not
one for the board's chip cannot select the project. It is a `fail` when the readings were not steady (a loose
contact?).

The output's `MEM:` lines say how much of the microcontroller's heap was free, each after a collection: with the
command server loaded, before the walks, while each pin-id round sends, and after the test. They call it "the RP2's
heap" on an RP2040 and an RP2350 alike. The boot report keeps the lines just before the `WIRING:` line, so `MEM:`,
`PULLS:`, `CONSOLE:`, `RESTORE:` and `FALLBACK:` are said again there. So are the `READINGS:` lines of a fail.

### What the wiring test does not cover

* Four shorts are not seen: JB9 with JB10, JC9 with JC10, JB9 with JC10 and JB10 with JC9. Each joins `uio[6]` and
  `uio[7]`, or their copies, which agree with each other, as the two are driven together. (JB9 with JC9 and JB10
  with JC10 are seen: the line is then held low, not by the Pi's pull-up.)
* The least free heap the test accepts, `MIN_HEAP_FREE`, is 27000 bytes. It comes from one TT07 board, on an RP2040:
  its largest drop of free heap, 17424 bytes, plus headroom. The same floor is used on an RP2350, where the drop has
  not been measured ([fpgas.online-test-designs issue 383: the RP2350 parts of the tt-asic wiring test have not been
  measured](https://github.com/fpgas-online/fpgas.online-test-designs/issues/383)).
* A board on another shuttle may need more: its shuttle file is bigger (TT06's is about twice TT07's), so its SDK
  leaves less heap. Such a board fails loudly (`RP2 heap too low`).
* A short between neighbouring wires is named by the two HAT pins that read as one. For `uio[6:7]`, which are driven
  together, the line names the pair of pins, not which of the two.

## TT FPGA identity

The site makes [rpi-hwid](https://github.com/mithro/rpi-hwid)'s Tiny Tapeout label for a TT board from the
[Tiny Tapeout fields](../identity.md#tiny-tapeout-fields) in its identity. Only rpi-hwid reads them: it asks the
Tiny Tapeout SDK on the demo board's microcontroller over its REPL, which needs the board's port, `/dev/ttyACM0`. Outside the
check, `fpgas-tt.service` holds that port.

So the boot check reads them while it holds the port: with `fpgas-tt.service` stopped (when it was running),
and before the first test loads a design, it first checks that the board's `main.py` is still the SDK's own
(`tt_main_py.py`: a read of its SHA-256, compared with the one recorded for the SDK release the board runs;
visitors have the board's Python prompt and can change it; this step does not need rpi-hwid), then starts the board's SDK (`tt_sdk_start.py`: a soft reset from the
friendly REPL, which runs the board's `main.py`; rpi-hwid reads only what the SDK built at start-up) and then
runs `rpi-hwid tinytapeout --json --no-stop-service`. A board whose `main.py` is not the SDK's own, or whose SDK does not start, is an
`error` with that reason, and rpi-hwid is not run. It then
starts `fpgas-tt.service` again after the tests, as it always does, whatever rpi-hwid did.
`--no-stop-service` tells rpi-hwid to leave the service alone.

* The packages do not depend on rpi-hwid (it comes from its own apt repository). The check looks for the
  `rpi-hwid` command on `PATH` and runs it; it never imports it.
* rpi-hwid lists every MicroPython RP2 board on USB. The check uses the one whose `usb_serial` is the board's
  USB serial, and copies its fields into the identity under rpi-hwid's names.
* Without rpi-hwid, the fields are left out and `tinytapeout_note` says why. The board cannot then say which
  Tiny Tapeout board it is, so the check is an `error` and nothing is loaded: install `python3-rpi-hwid`.
* When rpi-hwid is installed but cannot say who the board is, `tinytapeout_error` says why, and the check is
  an `error` and nothing is loaded. That is the case when rpi-hwid fails, prints no JSON, does not list the board, finds no Tiny
  Tapeout SDK on it, or gives `null` for `mcu`, `chip`, `demoboard` or `sdk`, which every TT FPGA board has.
* A field rpi-hwid leaves out is left out of the identity too, so `--identify` says it is missing.
* The identity always has `usb_serial` (the same as `serial`): the site drops a TT board without one.
* A check asked for a test the board does not have stops before it takes the port, and does not run rpi-hwid.
  A TT FPGA board whose Pi has no bitstreams package installed is still identified, rpi-hwid included: the
  check reads the board's word first, since that is what settles its variant, and only then finds no bitstreams
  to load. It is then an `error` and nothing is loaded (`testbench.py`, `check`;
  `test_an_fpga_board_with_no_bitstreams_is_an_error_identified_once_and_nothing_is_loaded`).

`fpgas-verify --identify` does not take the port. It takes these fields from the boot report, matching the
board there by `usb_serial`.
