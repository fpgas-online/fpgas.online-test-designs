# fpgas-verify: how it is used in fpgas.online

You run fpgas.online's fleet and want to know how the check is installed and run there, what it sends the
site, how a deploy reaches it and how to collect every Pi's result.
Every fpgas-verify page is listed in [fpgas-verify](../verify.md).

| What | How |
|---|---|
| Install | every netbooted Pi at a site shares one read-only NFS root, built with `fpgas-online-all-boards` (infra `roles/onpi/tasks/fpga_verify.yml`) |
| Publishing | the root carries `/etc/fpgas-verify/fleet.ini` with `[verify]` and `publish = on` (infra `roles/onpi`); without it the check sends nothing and the site never lists the board |
| When | `fpgas-verify.service` runs it once per boot, and only then: to check a Pi again, reboot it. It starts after `fpgas-fleet-agent.service` and before `fpgas-tt.service` (ordering only); time limit 30 minutes |
| State | `/var/lib` is on the root's tmpfs overlay, so every boot is a first run and `changed` never fires |
| No board | Orange Pis, or a Pi whose board is off, report `missing`, a fail; the Pi still boots and takes ssh |
| Result | anything but `pass` leaves the unit failed; the summary is in `journalctl -b -u fpgas-verify` |
| Site | the fleet app ([site](https://github.com/fpgas-online/fpgas.online-site) `fleet/src/fleet/services.py`) keeps each Pi's state for **this boot**: `verifying` from `fpga-verifying` until `fpga-verified`, then its result. `/fleet/` lists them |
| Gate | every page that offers a board offers only a Pi that has checked in recently and whose state for **this boot** is `pass` (site `fleet/src/fleet/services.py`, `is_offered`), and leaves out a board that is held; there is no setting to turn this off |

## Events

The check tells the site what it is doing as it goes. `fleet-event` (from
[setup-pi](https://github.com/fpgas-online/fpgas.online-setup-pi)) sends each over MQTT to
`fpgas/<site>/pi/<serial>/event`. The names and details are `EVENTS` in
[`runner.py`](../../verify/src/fpgas_online_verify/runner.py):

| Event | When | Details |
|---|---|---|
| `fpga-verifying` | the check starts | `started_at` |
| `pi-identified` | once the boards are known, or the search for them failed, and before any board is reported found; only in a whole check on a Pi, which reads the Pi's own facts | `schema` (`pi-identity/1`), `reader`, then the Pi's own facts for its label, or `reader_error` when they could not be read; and `user_bus` (what became of the user-bus scan) with the facts, and with a scan that failed ([the Pi's own facts](../identity.md#the-pis-own-facts-pi-identified), [`pi_identity.py`](../../verify/src/fpgas_online_verify/pi_identity.py)) |
| `fpga-board-found` | for each board found | `board`, `variant` (`-` for a Tiny Tapeout board, which says what it is later), `where` (PCI slot, USB path or JTAG IDCODE) |
| `fpga-no-board` | no board was found | `reason` |
| `fpga-board-identified` | exactly once for each board found: an Acorn once PCIe and JTAG have said who it is, any other board before its tests; a board whose check stops first, or that is not checked (`--test` naming none of its tests), from what finding it showed | `schema` (`fpga-identity/1`) and the board's [identity](../identity.md) |
| `fpga-test-started` | each test starts | `board`, `test` |
| `fpga-test-finished` | each test ends | `board`, `test`, `result`, `reason` |
| `fpga-verified` | the check is done | the report, flattened: `result`, `mode`, `reason`, `recovery0`, `recovery1`… (what the check did about a board hidden from the Pi, a sentence each, when neither `reason` nor a board's warnings say it); per board `board0` (`netv2 a7-35 fail`), `board0_reason`, `board0_tests` (`jtag=pass uart=pass ddr=fail flash=pass`), `board0_not_run` (the names in `not_run`, when there are any), `board0_not_run_<test>` (why that test did not run), `board0_planned`, `board0_groups`, `board0_not_applicable_<check>` ([the planned-tests fields](#the-planned-tests-fields)), `board0_left_running` (the design's name), `board0_warnings` (the board's `warnings`, [the report](report-and-state.md)), `board0_bitstreams`, `board0_state_*`, `board0_identity_*`, `board0_identity_error` (why the board's identity is not there, when it could not be flattened); and `changed0`, `changed1`… (each change since the state the last check recorded, [the report](report-and-state.md)) |

* `board` is the board's name, or `name@where` when there are two of a kind.
* In `board0`, a Xilinx PCIe card that the Acorn's check found but whose IDs name another board (a PCIe Screamer, a
  PicoEVB) is `xilinx-pcie - <result>`; what it is, is in `board0_reason`. The progress events still say `acorn`.
* `fpga-verifying` and the progress events each wait at most 15 s, so a broker that is down does not hold up
  the check; `fpga-verified` waits at most 60 s.
* If an event before `fpga-verified` cannot be sent, no more progress events are tried that run, but
  `fpga-verified` still is.
* A failure to send is reported on stderr and does not change the result; the report stays in
  `/run/fpgas-online/verify.json`.
* Nothing is sent without `publish = on` (above). With it, `--test` runs and `--no-publish` still send nothing.

The progress events of an Acorn passing every test, in order, with their details (the check run against the
tests' fake Acorn, [`tests/acorn_fakes.py`](../../tests/acorn_fakes.py); the last 12 are cut):

```text
fpga-board-found {"board": "acorn", "variant": "cle-215+", "where": "0001:01:00.0"}
fpga-test-started {"board": "acorn", "test": "pcie-link"}
fpga-test-finished {"board": "acorn", "test": "pcie-link", "result": "pass", "reason": ""}
fpga-test-started {"board": "acorn", "test": "pcie-bar0"}
fpga-test-finished {"board": "acorn", "test": "pcie-bar0", "result": "pass", "reason": ""}
fpga-test-started {"board": "acorn", "test": "rp1-pio"}
fpga-test-finished {"board": "acorn", "test": "rp1-pio", "result": "pass", "reason": ""}
fpga-test-started {"board": "acorn", "test": "jtag"}
fpga-test-finished {"board": "acorn", "test": "jtag", "result": "pass", "reason": ""}
fpga-board-identified {"board": "acorn", "kind": "acorn", "variant": "cle-215+", "bdf": "0001:01:00.0", "soc_model": "cle-215+", "identifier": "fpgas-online Acorn PCIe SoC cle-215+ 2026-09-21 14:23:32", "build": "operational", "dna": "0x0054b48664b04854", "idcode": "0x13636093", "idcode_version": "1", "idcode_part_number": "0x3636", "idcode_manufacturer_id": "0x049", "idcode_manufacturer": "Xilinx", "idcode_device": "XC7A200T", "flash_jedec": "0x010219", "flash_extended_id": "0x4d0180", "flash": "S25FL256S", "flash_size_bytes": "33554432", "flash_status": "0x00", "flash_config": "0x02", "flash_quad": "true", "flash_uid": "a0a1a2a3a4a5a6a7a8a9aaabacadaeaf", "flash_uid_bits": "128", "flash_uid_state": "read", "flash_uid_opcode": "0x4b", "flash_sfdp": "none", "flash_source": "pcie", "schema": "fpga-identity/1"}
```

They come between `fpga-verifying` and `fpga-verified`.

## The planned-tests fields

`fpga-verified` says what each board's whole check should run, not only what ran, so a board whose check
stopped early still shows every test it did not get to. For board `i`, all values are flat strings:

| Field | Value |
|---|---|
| `board<i>_planned` | every test the check should run, in running order, space-separated. Also set when the check stopped early |
| `board<i>_groups` | each planned test and its group (`basic`, `memory`, `peripherals` or `board-specific`), as `test=group`, space-separated |
| `board<i>_not_run` | the names of the tests that did not run, joined with `, ` |
| `board<i>_not_run_<test>` | for each planned test that did not run, why: the check stopped before it (with the reason), or `no boot-check test yet: fpgas.online-test-designs #N` for a test not written yet. An entry of `not_run` that is not a planned test (the Acorn's `scratch over P2 UART`, part of `scratch`) has no key of its own: it is in `board<i>_not_run`. A reason longer than 300 characters (what the site keeps) is cut, ending ` … (the whole reason is the board's)` |
| `board<i>_not_applicable_<check>` | why the board cannot have that common check (`jtag`, `wiring`, `flash`, `ddr`, `uart` or `ethernet`) |
| `board<i>_about_<test>` | for each planned test, what it checks, in one line of at most 120 characters, as `over its FT2232H, the JTAG IDCODE is an XC7A35T's and the device DNA reads` (an Arty's `jtag`); a derived `wiring`'s is its `board<i>_wiring_from` text. The site's check headers and should-have-run titles show it |
| `board<i>_wiring_from` | for a `wiring` derived from other tests (NeTV2, Fomu, Acorn), which tests cover which wires, as `its two cables: P1 (jtag), and P2 (p2-uart, p2-serial and p2-gpio)`; sent whether or not it ran |

A planned test with no boot-check test yet fails the board, so the site does not offer it until the test exists
(Tim, 16 Oct 2026: "Fail until tested"). What each board type plans, and why a check does not
apply, is in [what each board type's check plans](tests.md#what-each-board-types-check-plans).

## How a deploy picks up new packages

1. A commit lands on `main`. When its builds pass, [`collect-bitstreams.yml`](../../.github/workflows/collect-bitstreams.yml)
   uploads the packages to that build's own release, `build-<version>` (for example `build-0.0.post795`). It does not wait
   for the PCIe Enumeration build, whose bitstreams are in no package: a red PCIe run does not stop the upload.
2. [fpgas-online/apt](https://github.com/fpgas-online/apt) pulls them into <https://apt.fpgas.online> within 15 minutes.
3. Infra CI (`nfsroot-build.yml`) builds the NFS root image with the latest packages, as
   `ghcr.io/fpgas-online/nfsroot:ci-<run>`; on infra `main` it moves `bookworm-armhf` once a virtual Pi has
   netbooted it.
4. An operator runs infra `site.yml --limit fpgas.online` (optionally `-e img_nfsroot_image=…:ci-<run>`), which
   unpacks the image on tweed.
5. Each Pi's `nfsroot-watchdog` reboots it in its own slot, 20 s apart (a two-switch site takes about 33 minutes).
6. Each Pi runs the new `fpgas-verify` at boot and publishes the result; the gate follows.

## Collecting the result of every Pi

[`scripts/collect_verify_status.py`](../../scripts/collect_verify_status.py) reads every Pi's report, unit state,
installed version and (with no report) journal over SSH. It only reads, so it is safe while boards are in use.

```bash
uv run --no-project python scripts/collect_verify_status.py \
    --jump USER@JUMPHOST --subnet A.B --ports 'SWITCH:FIRST-LAST ...' --exclude 'SWITCH:PORT ...' \
    --known-hosts FILE --host-key-alias ALIAS \
    --ssh-config ../fpgas.online-infra/ansible/ssh.cfg            # every port --ports names
uv run --no-project python scripts/collect_verify_status.py --jump USER@JUMPHOST --subnet A.B \
    --known-hosts FILE --host-key-alias ALIAS --host <a Pi's address> --json tmp/verify.json
```

* It goes through a jump host (`--jump`, or `$FPGAS_JUMP_HOST`) as `root` (`--user`) to each Pi. The Pi on switch S,
  port P is at `A.B.S.P`. A site's values are options with no default: a run without one stops and names each one
  missing (`--ports` and `--exclude` are not needed with `--host`). See the script's `--help` for `--host`, ….
  A site keeps them in fpgas.online-infra:
  * `USER@JUMPHOST`: the accounts on the gateway are in `docs/access/tweed.md` (its accounts table), and the jump
    to a board in `docs/access/logging-in.md` (the row "a board, as the automation account").
  * `A.B`: `pib_network` in `ansible/inventory/host_vars/fpgas.online.yml`.
  * `--ports`: the same file's `switches` list, each switch's `index` and `access_ports`, with comments on what
    each range holds.
  * `--exclude`: the Orange Pis' FEL hub host, which the same file's `sunxi_boards` rows name in `host`. That is a
    Pi's name, `pi-sw<S>-p<P>`, from which its switch and port follow.
* Exit: 2 if the jump host is unreachable; 1 if no Pi, or some Pi, could not be read; else 0.
* The Pis share one host key, so one alias serves every Pi: fpgas.online-infra's
  `ansible/roles/fixpi/tasks/netboot.yml` generates it once in the shared NFS root (the task "Pre-generate SSH host
  keys in NFS root"). `FILE` and `ALIAS` are a file and a name of your choosing: the key is kept as `ALIAS` in
  `FILE`, learnt on first use. After a deliberate rekey: `ssh-keygen -R ALIAS -f FILE`.
* The site's `/fleet/` page shows each Pi's boot check result, and a column for each check.
