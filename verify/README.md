# fpgas-online-verify

Boot-time verification of the FPGA board attached to an fpgas.online Raspberry Pi: find the board, load the
fpgas.online test bitstreams into it, run their host tests, and catch a board or a flash that has changed
since the last run.

Installed from the fpgas.online apt repository; the full guide is [docs/verify.md](../docs/verify.md):

| Install | For |
|---|---|
| `fpgas-online-<board>` (acorn, arty, netv2, fomu, tt-fpga) | a Pi with that one board: not finding it is fatal |
| `fpgas-online-all-boards` | a netboot root, or a Pi that should find whichever board it has |
| `fpgas-online-multi-board` + `fpgas-online-<board>-tools` | the same, among the boards you choose |
| `fpgas-online-<board>-debug` | the tools for when a board's verify fails |

Commands: `fpgas-verify` (what the boot unit runs), `fpgas-<board>-verify`, `fpgas-<board>-debug`, and
`fpgas-acorn-flash`.

| Command | Does |
|---|---|
| `fpgas-verify --identify` | prints who the board is as one JSON document ([docs/identity.md](../docs/identity.md)), from reads that disturb nothing |
| `fpgas-verify --label [--out F] [--list]` | makes this Pi's and its board's labels with [rpi-hwid](https://github.com/mithro/rpi-hwid) (`rpi-hwid labels --this-host`) |

rpi-hwid is optional: `--label` runs its command if it is installed (`python3-rpi-hwid`, or the `labels`
extra: `pip install 'fpgas-online-verify[labels]'`) and says how to install it if not. Inside `--label`,
`FPGAS_VERIFY_IDENTITY` makes `--identify` print the outer run's document and every other mode refuse
([docs/verify/identity-and-labels.md](../docs/verify/identity-and-labels.md#identity-and-labels)).

The guide is [docs/verify.md](../docs/verify.md); the design notes are in
[docs/plans/2026-09-26-fpgas-online-verify-design.md](../docs/plans/2026-09-26-fpgas-online-verify-design.md).

From a checkout, without installing: `uv run --no-project python -m fpgas_online_verify --help` with
`PYTHONPATH=verify/src`.

## If you write a test: it can be stopped at any moment

systemd stops the boot check with SIGTERM, for example when the Pi restarts. A test that changed the Pi's pins or stopped
a service must put them back then too ([#393](https://github.com/fpgas-online/fpgas.online-test-designs/issues/393)).
The signal is only noted. The check acts on it at the places that look for it, by raising `Terminated`, which leaves
through every `finally`. So:

* **Run programs with the `run` your check is given** (`core.run`), not with `subprocess`. It looks for the stop while it
  waits, and ends the program first.
* **Call `core.stop_if_asked()` in every loop that waits for something else**, such as a register, a device or a port. A
  loop without it cannot be stopped. Give the loop a time limit too.
* **Put things back in a `finally`**, under `with core.uninterrupted():` when that takes more than one step. Use
  `core.restore_pins` for pins.
* **Never catch `BaseException` or `SystemExit` without raising it again**: `Terminated` is one.

A host test script (`designs/*/host`, `designs/_host`) is a program of its own, and gets the SIGTERM itself. If it changes
anything, it needs a handler that raises, must ignore further stops while it puts things back, and must give each step
of that a time limit, writes to a serial port included: a board that stopped dead takes none. All of it together must fit
in `core.SCRIPT_GRACE`, after which the script is killed. What it could not put back it prints on a line that starts
`Not put back:`, which the report of the stopped check repeats. `then_put_back` in
`designs/pmod-pin-id/host/identify_pmod_pins.py` does the signal part.

`tests/test_verify_stop.py` has tests of this to copy from.
