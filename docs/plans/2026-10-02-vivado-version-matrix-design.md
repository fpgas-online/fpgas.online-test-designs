# Vivado version matrix: building the Xilinx test designs with every Vivado and comparing the results

Date: 2026-10-02. Status: design, waiting for review. Nothing here is implemented; the measurements quoted
come from two throwaway spikes (67 builds) run on 2026-10-02 and 2026-10-03.

Related work this design must stay consistent with:

* [#14](https://github.com/fpgas-online/fpgas.online-test-designs/pull/14): three flows for every Xilinx
  design (`vivado-vivado`, `yosys-vivado`, `yosys-nextpnr`) and `build/<board>-<variant>-<flow>/` directories.
* [#93](https://github.com/fpgas-online/fpgas.online-test-designs/pull/93): self-hosted Vivado CI runners
  (KVM virtual machines) on the same machine this benchmark runs on.
* [#94](https://github.com/fpgas-online/fpgas.online-test-designs/pull/94): one bitstream flow and release for
  every Xilinx board.

## What it is for

Build the fpgas.online test designs for the Xilinx boards (Arty, NeTV2, Acorn / LiteFury) with every Vivado
installed under `/opt/xilinx` (38 versions, 2013.1 to 2026.1), keep everything, and compare. In priority order:

1. **How Vivado has changed on our designs since 2013.** Absolute numbers and the change relative to a
   reference version. The expectation to test: newer versions cost more memory and CPU and give better fmax
   and lower resource use.
2. **How much Vivado's output varies**, within one version and across versions. This decides how many builds
   per version priority 1 needs before a difference between two versions means anything.
3. **A corpus for prjxray-style analysis** (bit2fasm and similar), kept so no rebuild is needed later.

It also answers a plain compatibility question: which Vivado versions can build what LiteX emits today, and
what has to change for the ones that cannot.

For every build the report answers:

| | Question | Recorded as |
|---|---|---|
| a | Does the bitstream work on real hardware? | hardware test result per distinct bitstream (stage 3) |
| b | What resources were used? | primitives, LUTs, flip-flops, block RAM, DSP, used sites and tiles |
| c | What fmax was reached? | slack and fmax per clock, with the number of endpoints timed |
| d | Is the build deterministic? | bitstream payload hash and per-phase checksums across repeats |
| e | What did it cost? | CPU seconds, wall time, peak memory, I/O |

The campaign will be run again as the designs change, so it is a tool with an archive, not a one-off script.

## What has already been measured

Two spikes built LiteX's `uart` SoC for the Arty and its `ddr-memory` SoC for the Acorn, each generated once
and then built with LiteX's own `build_<name>.sh`, unmodified, in a bubblewrap sandbox under a 16 GiB memory
cap. 67 builds on 2013.1, 2013.4, 2014.4, 2015.4, 2016.2, 2017.2, 2019.2, 2025.2 and 2026.1. Scripts and
outputs are in `tmp/vivado-spike/` (not kept in git).

* **Identical inputs give identical bitstreams.** In every cell with repeats, the bitstream payload (the
  `.bit` with its header removed) was byte-identical. Only the header's time field differs.
* **Thread count does not change the result.** `set_param general.maxThreads 1` (AMD's documented work-around
  for repeatability, Answer Record 61599) gave the same payload as the default in every version tested from
  2014.4 to 2026.1, at 0 to 15% more wall time.
* **There is no seed.** No version documents a seed or deterministic option. The undocumented
  `place.adv.seedValue` (2025.2 and later) changed nothing on these 7-series designs.
* **Versions differ from each other.** For example, `uart`/Arty slack is +1.75 ns on 2017.2 and +0.74 ns on
  2026.1; Vivado's own peak memory figure rises from 2.5 GB to 3.7 GB.
* **Old versions do not time the design.** 2013.1, 2013.4 and 2014.4 time 21 or 7 setup endpoints where
  2015.4 and later time about 10,500 (Acorn) or 4,590 (Arty). LiteX's two `set_clock_groups -asynchronous`
  lines put the system clock in both groups; later versions warn (`[Vivado 12-3521] Clock specified in more
  than one group`) and time it anyway. The first version that times correctly is between 2015.1 and 2015.4.
* **2013.x builds the design and then fails.** 2013.1 and 2013.4 take the Acorn design through
  `write_bitstream`, then stop at `write_cfgmem`, a command added in 2014.1.
* **Parts.** The Arty's `xc7a35ticsg324-1L` exists from 2014.4; `xc7a35tcsg324-1` and the NeTV2's
  `xc7a35t-fgg484-2` from 2013.4; the a100t and a200t parts in all 38 versions.
* **Default thread counts differ by version.** `general.maxThreads` is 4 in 2013.1 and 2013.2 and 8 after;
  `synth.maxThreads` appears in 2015.3 at 4 and becomes 7 in 2024.2.
* **Build times** with four builds side by side: 1.5 to 3.5 minutes (`uart`/Arty), 4 to 5.5 minutes
  (`ddr-memory`/Acorn).

Three consequences shape the design:

1. Repeats of an identical build carry no information about spread. The spread of what a version can produce
   has to be measured with small, functionally neutral changes to the input (see "Stage 1").
2. A slack figure is only comparable between versions if the number of endpoints timed is comparable. That
   count is recorded beside every slack, and a cell that times far fewer endpoints is flagged, not ranked.
3. Checkpoints (`.dcp`) are never byte-reproducible (dates, absolute paths and run times inside). Determinism
   is judged on the bitstream payload and on the checksum Vivado logs after each phase.

## Deliverables

Four pieces, each with its own implementation plan. The first three are new repositories.

| | Deliverable | Owns | Does not own |
|---|---|---|---|
| A | **Vivado output library**: pure Python, no dependencies | parsers for `vivado.log`, utilization, timing summary, route status, DRC, power, IO and clock utilization reports, and the `.bit` header; a fixture corpus from every Vivado version with expected values | running anything |
| B | **litex-tool-perf**: a benchmark runner for LiteX designs, the same shape as fpga-tool-perf, with no dependency on it | target registry; toolchain and version selection; driving LiteX; sandbox, CPU slots and measurement; repeats, variants and patches; one run directory per build; a matrix command | campaign policy, spreadsheets, hardware |
| C | **A fork of fpga-tool-perf** | the same sandbox file as B; several Vivado versions; repeats; library A in place of its inline regular expressions | LiteX driving |
| D | **The campaign**, in this repository | which targets, versions and variants; the variance study; the report; hardware sessions | generic tooling |

* **A is shared.** B and C both depend on it, and it is written so LiteX, edalize or anyone else could.
  Report formats changed between 2013 and 2026; the campaign's archive supplies real reports from every
  version as fixtures.
* **B is meant for litex-hub eventually.** Until Tim says otherwise it lives in his own account. Nothing is
  created under `litex-hub` or `enjoy-digital`, and nothing is sent upstream to LiteX, without asking.
* **The sandbox is duplicated in B and C** as one self-contained file with no imports from the rest of the
  runner. If it grows complicated it becomes its own small library.
* **The contract between B/C and D is the run directory** (see "Archive"). D reads run directories and nothing
  else.

Build order: B as far as "runs and archives everything raw"; A against the archived reports; D stage 1;
D stage 2; C; hardware.

## One build

### Driving LiteX

The result must be what LiteX would have produced. LiteX's own build is two steps: it writes the Verilog, XDC,
Tcl, memory files and `build_<name>.sh`, then runs `bash build_<name>.sh`. The runner has two modes:

* **split** (the default). LiteX runs once per target with `--no-compile-gateware`. Each build takes a fresh
  copy of the generated tree, sources `/opt/xilinx/Vivado/<version>/settings64.sh`, and runs
  `bash build_<name>.sh` unmodified. One generated tree serves every version, repeat and variant, so any
  difference between two builds comes from Vivado.
* **oneshot**. The target script with `--build`, end to end. Used once per target on one version to show that
  split and oneshot give the same payload, and whenever a target's own post-build checks must run (the Acorn
  full design's pin check).

LiteX's Tcl names sources by absolute path. Each fresh copy of the tree is bound, inside the sandbox, at the
path it was generated for, and the Python environment is bound read-only at its real path, so nothing in the
generated files is rewritten.

The LiteX step and the Vivado step are measured separately. Generating the same target three times and
comparing the trees shows whether LiteX's own output is byte-stable.

Flows follow #14: `vivado-vivado` first, `yosys-vivado` as a second toolchain axis, `yosys-nextpnr` as the
open-tool reference column in the report.

### Sandbox

Each step is a transient systemd unit wrapping bubblewrap.

* **systemd unit** (started with `sudo systemd-run`): `AllowedCPUs` set to the slot's CPUs,
  `AllowedMemoryNodes` to the slot's NUMA node, `MemoryMax` (default 16 GiB), `MemorySwapMax=0`, `TasksMax`,
  a wall-clock limit, and `Delegate=yes` to the calling user. The user's own cgroup has no `cpuset`
  controller, which is why this one call needs root.
* **Inside the unit**, unprivileged: a supervisor places the payload in a child cgroup with
  `memory.oom.group=1`. A build that exceeds its limit is killed whole, nothing else is touched, and the
  supervisor survives to record the kill.
* **bubblewrap view**: `/` read-only; `/home` hidden except the Python environment (read-only) and the build
  tree (read-write, at its fixed path); empty `HOME`; fixed hostname; private PID namespace; a fixed minimal
  environment (`LANG=C`, `TZ=UTC`); no network, except for versions whose licence must see the host's network
  interface (2026.1).

The 16 GiB default is four times the largest peak Vivado reported in the spikes (3.8 GB on the xc7a200t).

### CPU slots and the shield

The machine has two NUMA nodes of 22 cores (44 threads) each. Tim allows a benchmark 25 to 50% of the CPUs.

* **Slots.** NUMA node 1 (CPUs 22-43 and their siblings 66-87) gives 5 slots of 4 cores and 8 threads each,
  matching Vivado's default of 8 threads, plus 2 cores for the runner. The slot count is configurable down
  to 2 (25%).
* **Shield.** While a campaign runs, `AllowedCPUs` on `system.slice`, `user.slice`, `machine.slice` and
  `init.scope` is set (runtime only) to node 0, so nothing else is scheduled on the slots. It is released when
  the run ends, and a systemd timer releases it if the runner dies. Kernel threads and interrupts stay where
  they are; the report says so.
* **Disk, not CPU, is the contended resource here.** When measured, CPU pressure was 0 and I/O pressure about
  58% (backups). 34 of the 38 Vivados are on spinning disks behind an NVMe cache. CPU seconds are therefore
  the primary cost figure and wall time the secondary one, with the I/O pressure during each run recorded.
* **#93's runner virtual machines** are in `machine.slice`, so the shield confines them to node 0 for the
  length of a campaign. #93 assigns its slots to NUMA nodes in its own configuration; the two need to agree
  (see "Open decisions").

### What is measured

Per step, for the LiteX step and the Vivado step separately:

| Quantity | Source |
|---|---|
| CPU seconds, user and system | cgroup `cpu.stat` at exit |
| Wall seconds | supervisor clock |
| Peak memory, total | cgroup `memory.peak` (includes page cache charged to the run) |
| Peak memory, anonymous | `memory.stat` sampled once a second |
| Peak memory, as Vivado reports it | `vivado.log`, per command |
| Bytes read and written | cgroup `io.stat` |
| Contention | pressure-stall figures for CPU, I/O and memory, for the machine and for the unit |
| Threads Vivado used | `vivado.log`, per command |
| Outcome | exit code, signal, out-of-memory events, timeout |
| Cache state | whether that Vivado's install tree was evicted from the page cache first |

A cold-cache run evicts one Vivado tree with per-file `posix_fadvise(DONTNEED)`. The machine's page cache as
a whole is never dropped.

From the build's own outputs, through library A:

| Quantity | Source |
|---|---|
| Bitstream payload hash; header fields | `.bit` |
| Per-phase checksums, compared by phase name | `vivado.log` |
| Slack per clock (setup, hold, pulse width); endpoints timed; fmax = 1 / (period - slack) | timing summary |
| LUTs, flip-flops, block RAM, DSP, IO, clocking, and the primitive table | utilization reports |
| Used sites and tiles | a separate Vivado step that opens the routed checkpoint (measured separately, changes nothing LiteX wrote) |
| Messages by ID and severity; the first error and the Tcl command it came from | `vivado.log` |
| Route status, DRC violations, estimated power | their reports |

Fmax here is at the design's own constraint: Vivado stops optimising once timing is met. The highest
achievable fmax needs an over-constraint sweep, which is stage 4.

### Outcomes

A failed build is a result. Each build ends in one of: built; built, script failed afterwards (for example
at `write_cfgmem`); unsupported part; Tcl error (command and message ID); licence; timeout; out of memory;
crash. The campaign carries on, and a re-run skips any run directory that is already complete.

## Patches

Some versions need the LiteX output changed, to build at all or to be comparable. These changes will probably
go upstream to LiteX one day, so each is recorded.

* **Unpatched is always a variant.** Every version gets a build of exactly what LiteX emits. A patched build
  is a second variant beside it.
* **A patch is a named object in litex-tool-perf**: an ID, a transform of the generated tree (a unified diff,
  or a small function over the Tcl or XDC), the versions it applies to, the reason, the runs that are its
  evidence, and an upstream status that starts at "not sent".
* **Every run records its patch set** (IDs and content hashes).
* **A ledger in this repository** (`docs/vivado-litex-patches.md`) lists each patch, the versions that need
  it, and what the equivalent change to LiteX's `vivado.py` or to the gateware script would be.

Known so far:

| ID | Change | Versions | Evidence |
|---|---|---|---|
| C1 | Skip `write_cfgmem` where the command does not exist | 2013.1-2013.4 | build stops there after writing the bitstream |
| C2 | Arty: use `xc7a35tcsg324-1` where `xc7a35ticsg324-1L` is unknown | 2013.4-2014.3.1 | `get_parts` on all 38 versions |
| C3 | Keep the system clock out of the second clock group | needed up to some version in 2015.1-2015.3; a warning in every version | 21 or 7 endpoints timed instead of thousands |
| D1 | `set_param bitgen.maxThreads 1` | 2016.1, 2016.2 | AMD Answer Record 68006: multithreaded `write_bitstream` can write wrong bits. Not reproduced on `uart`/Arty |
| S*k* | Neutral perturbation *k* (see "Stage 1") | all | the only source of spread |

C3 may be better fixed in the gateware scripts (the constraint comes from
`add_false_path_constraints(cd_sys.clk, pll.clkin)`); the ledger records both forms.

## The campaign

Targets are the Xilinx gateware scripts under `designs/`, by board and variant as #14 names them: seven
single-function designs on the Arty (a7-35), NeTV2 (a7-35, a7-100) and Acorn (cle-215+, cle-215, cle-101),
and the Acorn full test design (three variants, golden and operational). About 45 targets.

### Stage 0: the runner

Build B far enough to run and archive builds. Then, with real Vivado:

1. `uart`/Arty on the four versions on local disk (2017.2, 2019.2, 2025.2, 2026.1): split and oneshot agree;
   the numbers match the spike.
2. One pass of `uart`/NeTV2 and `ddr-memory`/Acorn over all 38 versions, unpatched: a first compatibility
   table, and report fixtures from every version for library A.
3. A check that a neutral perturbation changes the placement in old and new versions.

### Stage 1: variance, at a few versions

Seven versions (2013.4, 2015.4, 2017.2, 2019.2, 2022.2, 2025.2, 2026.1) by four targets (`uart`/Arty,
`ddr-memory`/Arty, `ethernet-test`/NeTV2, `ddr-memory`/Acorn): 28 cells.

| | Experiment | What varies | Builds per cell |
|---|---|---|---|
| E0 | LiteX stability | generate the same target three times | per target |
| E1 | Repeatability | nothing | 2 |
| E2 | Environment | one thing at a time: `--vivado-max-threads 1`; another slot; another build path; cold cache | 4 |
| E3 | Neutral perturbation | patch S1 to S32 | 32 |

* **E1 and E2 are checks.** The spikes found no variation; these confirm it on more designs and under the
  real sandbox. A difference would be a finding and is located by the per-phase checksums.
* **E3 is the measurement.** Patch S*k* appends `set_clock_uncertainty -setup` of *k* picoseconds on the
  system clock to the XDC. The design's function is unchanged; reported slack is corrected by *k* before fmax
  is computed. The 32 results per cell give the spread of slack, fmax, LUTs, flip-flops, CPU seconds and
  memory that one version produces.
* **2013.4** runs with C1 (and C2 on the Arty), and both without and with C3, since without C3 its timing
  figures mean nothing.

About 1,070 builds; of the order of 15 hours on 5 slots.

What stage 1 decides, for Tim's review before stage 2:

* per version, whether builds are deterministic, and anything that breaks it;
* per metric, the spread within a version (median, interquartile range, range);
* how many perturbations per cell stage 2 needs. Default rule: enough that the uncertainty on a version's
  median fmax is under 2% of the median.

### Stage 2: every version

All 38 versions by all targets (about 1,700 cells). Per cell: one unpatched build; one build with the patches
that version needs, where it needs any; one repeat. Perturbations run only on the four stage 1 targets (152
cells), at the count stage 1 set.

Size, at about 4 minutes a build on 5 slots:

| Part | Builds | Time |
|---|---|---|
| Unpatched build and one repeat, every cell | about 3,400 | about 2 days |
| Patched builds (2013.1 to the last version needing C3, and 2016.1-2016.2) | about 500 | about 7 hours |
| Perturbations on the four stage 1 targets, at 16 per cell | about 2,400 | about 1.5 days |

Perturbing every target instead would cost about a day per perturbation; stage 1's result decides whether
that is worth it. Progress and an estimated finish time are reported from the run log.

### Stage 3: hardware

Only after stages 1 and 2 have been reviewed.

* Every board on welland.fpgas.online and ps1.fpgas.online may be used, provided other sessions using the
  hardware are told first. There is no API for exclusive use yet, so each session is agreed with Tim
  beforehand. The set of boards is discovered at the start of each session; it is changing while both sites
  are upgraded.
* One load per distinct bitstream payload, over JTAG only. Nothing writes a flash.
* Each session loads the current CI bitstream first and last as the control. Today's open-tool bitstreams
  already fail some tests (NeTV2 `ddr`, Arty `pin-id`), so a Vivado bitstream is judged against the control on
  the same board, not against all-pass.
* Bitstreams from 2016.1 and 2016.2 without D1, and from versions that did not time the design, are loaded
  like any other and marked as such.
* Loading and testing reuse `fpgas_online_verify` and `verify_hardware.py`.

### Stage 4: later

An fmax sweep by over-constraining; bit2fasm over the corpus; the fpga-tool-perf fork (C) catching up.

## Install-file tracing, for a minimal Vivado tree

Requested on 2026-10-03 by the "f.o vivado minimal" session, which is deriving a stripped Vivado install from
the files a build actually uses. An earlier attempt (TimVideos, 2015-2018) traced one build and failed on
coverage: a board that had not been traced did not build. This campaign builds every target on every version,
which is the coverage a trace needs.

What the runner provides; everything after it (the union per version, building the stripped tree) belongs to
that work, not to this design:

* **A `traced` variant**, one extra build per cell. It is the identical build with a file-access tracer
  recording its file and exec system calls. It is never one of the timed builds: the run is marked
  `instrumented`, and its time, CPU and memory are left out of every statistic.
* **The tracer is not chosen yet.** `strace` is ruled out: that session measured Vivado 2017.2 and 2025.2
  crashing (SIGSEGV) when ptrace-attached, in the same sandbox. Its recommendation, for Tim to decide, is an
  eBPF tracer run as root outside the sandbox and filtered by the build's cgroup.
* **What the runner exposes for any tracer**: each build is alone in its own systemd unit; the runner
  publishes that unit's cgroup path before the build starts, and calls a hook before the build (start the
  tracer and wait until it is attached) and after it (stop the tracer). The build command is unchanged.
* **The trace is valid if the payload matches.** A traced build must give the same bitstream payload hash as
  the cell's untraced builds; the report flags any that does not.
* **Kept per traced run**, under `trace/` in the run directory: the raw trace log (zstd), and a manifest of
  every path touched: the path as accessed, its resolved real path, the kind of access (exec, open, stat,
  readdir, readlink), whether it succeeded, and the executable that made it. Paths outside the Vivado tree
  stay in the manifest (system libraries, the licence file, files under `HOME`).
* **An install override.** The runner can bind another directory over a version's install directory inside
  the sandbox, so a stripped tree is validated the same way: same payload hash as the full install.

The install is always entered through `/opt/xilinx/Vivado/<version>/settings64.sh`. For 34 versions that path
is a chain of symlinks ending under `/space-new/xilinx/<version>/`, and Vivado's own logs show the resolved
path, so the manifest records both and the override binds at the resolved directory.

## Archive

```
<archive>/
  trees/<sha256>/      the tree LiteX generated, and a manifest: target, arguments, this repository's commit,
                       the commit of every LiteX package, uv.lock
  runs/<campaign>/<target>/<flow>-<version>/<variant>/<rep>/
      meta.json        results (fpga-tool-perf's field names: max_freq, resources, runtime, versions), plus
                       inputs: tree hash, patch set, slot, CPUs, cache state, sandbox settings
      measure/         cgroup totals, one-second samples, pressure figures
      out/             the whole build directory: .bit, .bin, the three checkpoints, every report,
                       vivado.log, the journal
      analysis/        the used-sites-and-tiles step
      trace/           traced variant only: the raw trace log and the manifest of paths touched
  hardware/<session>/  results keyed by bitstream payload hash
  index.sqlite         derived from the run directories; rebuildable
```

* Runs are never overwritten. A re-run is a new repeat number.
* Builds work on local SSD and are moved into the archive when complete.
* Keeping whole build directories, checkpoints included, is what makes the corpus usable later without
  rebuilding. The Acorn designs set `BITSTREAM.GENERAL.COMPRESS TRUE`; the analysis step can write an
  uncompressed bitstream from the routed checkpoint for tools that need one.
* Size: 15 to 100 MB per run, so a few hundred GB for stages 1 and 2.

## Report

One `.xlsx`, generated from the index at any time, with native charts. It grows stage by stage.

| Sheet | Content |
|---|---|
| Methods | machine, slots, versions, targets, patch ledger, definitions |
| Runs | one row per run, every raw number |
| Compatibility | version by target: builds unpatched, builds with patches (which), fails (first error) |
| Determinism | per cell: payloads identical or not; if not, the first phase that differs |
| Variance | per cell and metric: count, median, interquartile range, range |
| Trends | per target across versions: absolute, and relative to a reference version, with the spread |
| Resources, Timing, Cost | LUTs, flip-flops, block RAM, sites, tiles; slack, endpoints timed and fmax per clock; CPU seconds, memory, wall time cold and warm |
| Hardware | per payload: boards, tests, result against the control |

## Testing

* **Library A.** Each parser runs against fixtures from every version that produced that report, with the
  expected values checked in. A new Vivado version is a new fixture set.
* **Runner B, without Vivado.** A fake toolchain (a shell script) exercises generation, copying, variants,
  patches, the archive and resuming. The sandbox has three tests of its own: a payload that exceeds its
  memory limit is killed and recorded while the machine is unaffected; a payload sees only its slot's CPUs;
  the shield goes up, comes down, and comes down by itself when the runner is killed.
* **Runner B, with Vivado.** Stage 0, step 1.
* **Campaign D.** The report is generated from a small checked-in set of run directories and compared with
  expected cell values.

## What this depends on

* **#14 merged, or the campaign based on its branch.** On `main`, thirteen gateware scripts fail with
  `--toolchain vivado` because `patch_yosys_template()` is called unconditionally
  ([#102](https://github.com/fpgas-online/fpgas.online-test-designs/issues/102)); #14 makes that a no-op
  under Vivado and gives every build a `<board>-<variant>-<flow>` directory.
* **`build_soc()` honouring an output directory.** It replaces `--output-dir` with
  `designs/<design>/build/<board>`; the runner needs to say where a tree is generated.
* **Packages on the machine:** none new for stages 0 to 2. bit2fasm (stage 4) needs prjxray.

## Open decisions

1. **Names and owners** of the three new repositories. Working names: `vivado-reports` (A),
   `litex-tool-perf` (B); C is a fork of `chipsalliance/fpga-tool-perf`. All in Tim's account until he says
   otherwise. Licence: Apache-2.0, as this repository and fpga-tool-perf.
2. **Where the archive lives.** Proposed: `/space/fpgas-online/vivado-matrix/` (41 TB free).
3. **Sharing the machine with #93's runners.** Proposed: the shield confines the runner virtual machines to
   NUMA node 0 while a campaign runs, and #93's configuration puts its slots on node 0.
4. **The 2% target** for stage 2's perturbation count.
5. **Where C3 is fixed**: as a patch to the generated XDC, in the gateware scripts, or both.

## Not in this design

* Publishing Vivado bitstreams as releases (#94 and #14's `publish_vivado_bitstreams.py`).
* CI runners (#93). The benchmark runs by hand on big-storage.
* Non-Xilinx boards.
* Sending anything to LiteX, litex-hub or enjoy-digital.
