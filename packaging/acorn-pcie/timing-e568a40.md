# Timing of the pinned Acorn PCIe release (e568a40)

**A record of the existing build, found after the fact.** The release
`vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd`, pinned in `release.toml`, carries no timing
report and no timing field (test-designs issue 507). Its build tree was found on 28 December 2026,
still in a worktree of this repository whose HEAD is e568a40, and its timing reports were read there.

**The build tree is the release's:**
- **The files:** every one of the 48 files in the release's `manifest.json` matches the file in that tree by sha256 (48 match, 0 differ).
- **The manifest:** the one compared hashes to `release.toml`'s `manifest_sha256` (`0b7a6efb…5115`).
- **The reports:** each `gateware/sqrl_acorn_timing.rpt` was written by Vivado v.2025.2, less than a minute before that image's `.bit`, by LiteX's `report_timing_summary -datasheet -max_paths 10 -file sqrl_acorn_timing.rpt` after routing (Design State "Physopt postRoute").

**The result:** all six images met timing. Each report's Design Timing Summary has no negative
slack (setup WNS/TNS, hold WHS/THS, pulse width WPWS/TPWS), 0 failing endpoints, and the verdict
"All user specified timing constraints are met.".

| image | WNS (ns) | TNS (ns) | WHS (ns) | THS (ns) | WPWS (ns) | TPWS (ns) | failing endpoints (TNS, THS, TPWS) |
|---|---|---|---|---|---|---|---|
| `acorn-cle-101` | 0.672 | 0.000 | 0.048 | 0.000 | 0.000 | 0.000 | 0, 0, 0 |
| `acorn-cle-101-golden` | 0.912 | 0.000 | 0.048 | 0.000 | 0.000 | 0.000 | 0, 0, 0 |
| `acorn-cle-215` | 0.490 | 0.000 | 0.048 | 0.000 | 0.000 | 0.000 | 0, 0, 0 |
| `acorn-cle-215-golden` | 0.743 | 0.000 | 0.035 | 0.000 | 0.000 | 0.000 | 0, 0, 0 |
| `acorn-cle-215+` | 1.028 | 0.000 | 0.046 | 0.000 | 0.000 | 0.000 | 0, 0, 0 |
| `acorn-cle-215+-golden` | 0.679 | 0.000 | 0.017 | 0.000 | 0.000 | 0.000 | 0, 0, 0 |

The Design Timing Summary lines and verdicts, as the reports print them:

```text
acorn-cle-101 (report dated Thu Oct  1 15:42:13 2026)
    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints  TPWS Total Endpoints
      0.672        0.000                      0                34455        0.048        0.000                      0                34447        0.000        0.000                       0                 10304
All user specified timing constraints are met.

acorn-cle-101-golden (report dated Thu Oct  1 15:50:12 2026)
    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints  TPWS Total Endpoints
      0.912        0.000                      0                24248        0.048        0.000                      0                24241        0.000        0.000                       0                  6827
All user specified timing constraints are met.

acorn-cle-215 (report dated Thu Oct  1 15:42:50 2026)
    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints  TPWS Total Endpoints
      0.490        0.000                      0                34488        0.048        0.000                      0                34480        0.000        0.000                       0                 10320
All user specified timing constraints are met.

acorn-cle-215-golden (report dated Thu Oct  1 15:50:58 2026)
    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints  TPWS Total Endpoints
      0.743        0.000                      0                24248        0.035        0.000                      0                24241        0.000        0.000                       0                  6827
All user specified timing constraints are met.

acorn-cle-215+ (report dated Thu Oct  1 15:42:22 2026)
    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints  TPWS Total Endpoints
      1.028        0.000                      0                34507        0.046        0.000                      0                34499        0.000        0.000                       0                 10316
All user specified timing constraints are met.

acorn-cle-215+-golden (report dated Thu Oct  1 15:50:55 2026)
    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints  TPWS Total Endpoints
      0.679        0.000                      0                24248        0.017        0.000                      0                24241        0.000        0.000                       0                  6827
All user specified timing constraints are met.
```

The reports' sha256 (`gateware/sqrl_acorn_timing.rpt`):

| image | sha256 |
|---|---|
| `acorn-cle-101` | `e11437736067f5b06326552d098dada45c3851f547f1b46bfa00b7c13dfd46cd` |
| `acorn-cle-101-golden` | `cdfc4b9038c902b0e8863fc114dd8e950f8eae42b0950819c0359a79300ad737` |
| `acorn-cle-215` | `8e415edee4f9dd32a9356c77444efd1d5730bcf505c7e6272e7c35add1a661bb` |
| `acorn-cle-215-golden` | `65958dfe0dddf138ea24d2fa6726b81be6df8afe5cf762e5e3115ac11675af82` |
| `acorn-cle-215+` | `aab7b8f06e001ce0ccc3b33c8ed1bffe4e0aecbbf7cac289eb2007bf4de2f67b` |
| `acorn-cle-215+-golden` | `cccfe7860458c50ebacf54e1303c72ce496048fcd026b4e2385b07e275cfea88` |

**Where the reports are kept:** not in the release, which keeps exactly its published assets. A copy
of the six timing reports and the six post-synthesis ones is kept outside this repository; the
sha256 above identify them.

**From the next pinned release on:** `publish_release.py` writes each image's slack into the
manifest and refuses a build that misses timing (`designs/_shared/vivado_timing.py`).
