# FEMU-fdp-rocksdb

**Why does NVMe FDP's data-placement benefit shrink on a full SSD?**
A FEMU + RocksDB study that separates the *placement gain* of FDP from the *space cost of each reclaim unit handle*.

> **Status:** pilot study (Nov 2026) on the FEMU emulator, 2–3 runs per configuration on one server.
> Results are limited to FEMU's Initially Isolated (II) model and uniform random overwrites. They are not a claim about real FDP SSDs.

## Key results

All numbers are lab-server means of 2–3 runs (43 runs in total). WAF is measured over the last third of the overwrite phase.

| | 70% | 85% | 93% |
|---|---|---|---|
| Level-based placement (`lan`) vs. one group (`single`): WAF change | **−10.88%** (better) | **+3.26%** (worse) | **+5.84%** (worse) |
| Cost of 4 extra empty handles (`single` → `single6`) | +4.05% | +10.34% | +18.73% |
| Placement gain at equal handle count (`single6` → `lan`) | 14.35% | 6.42% | 10.85% |
| Three groups instead of five (`lan` → `lan3`): WAF change | −1.39% | +1.06% | **−6.77%** |
| Removing only the MANIFEST handle (`lan` → `lan5`): WAF change | – | – | **−4.93%** |

Percentages are computed from unrounded means, so recomputing them from the rounded WAF table below can differ by 0.01. `lan5` was run at 93% only.

- **The ranking flips between 70% and 85% utilization.** Level-based placement wins at 70% and loses at 85% and 93%.
- **Separating data lowered WAF in all six matched comparisons** (`lan` vs. `single6` and `lan3` vs. `single4`, at each utilization). The control policies attribute the high-utilization loss mainly to handle cost: open RUs that GC cannot reclaim. The cost of one handle grows from about 1% of WAF at 70% to about 4–5% at 93%.
- **One rarely written handle explains most of the 93% loss** (about 89% of `lan`'s excess WAF over `single`). MANIFEST receives about 0% of host writes. Giving it no handle of its own (`lan5`) lowers WAF by 4.93% versus `lan`, back to the level of `single` (+0.63%, within run-to-run spread).
- **Fewer groups help only at 93%.** Three groups (`lan3`) beat `lan` by 6.77% at 93%, but show no difference at 70% or 85% (within ±2%).
- **Run-to-run spread** for the same policy and utilization was 0.2–2.0%. That is smaller than the flip (about 16 percentage points between 70% and 93%) and the change in handle cost.
- **A second machine agreed in direction.** Single runs on a secondary PC (70% and 93%) gave the same sign as the server means for all 9 compared values. They are not included in the numbers above.

## Background

FDP lets the host tag writes with a placement ID (PID), so data with a similar lifetime lands in the same reclaim unit (RU) and GC copies less.
Each data group needs its own reclaim unit handle (RUH, "handle" below). GC cannot reclaim an RU that a handle is still filling, so handles take free space away from GC. In FEMU, every configured handle holds one open RU from the start, even before any data arrives, so each extra handle removes one RU of free space.
When the SSD is nearly full, that space cost can outweigh the placement gain.

Lan et al. reported on a real FDP SSD that FDP's WAF reduction drops from 33–37% at 70–80% utilization to 12–13% above 90%, but did not measure how much each cause contributes. This study measures the two effects separately with control policies.

## Setup

| Item | Value |
|---|---|
| Emulator | FEMU black-box SSD mode, FDP implementation from WARP (FAST'26) |
| Capacity | 24 GiB user (192 RUs), 211 physical RUs, OP 9.9%, RU 128 MiB |
| Isolation and GC | All RUHs Initially Isolated; GC copies go to the last RUH. Greedy GC: background below 10% free RUs, forced below 1% (90/99) |
| Storage engine | RocksDB 7.2.2 with the Lan et al. level-hint patch, TorFS (xNVMe), no compression |
| Workload | Load (`filluniquerandom`, 1 thread) → uniform random overwrite of 2× the logical data (4 threads); key 16 B, value 1 KB |
| Utilization | 70% / 85% / 93% target (actual 69.2% / 83.8% / 91.8%), sized with a calibrated space formula that includes 2 GiB of TorFS metadata |
| Host | 2× Xeon Gold 6226R (64 threads), 251 GiB RAM, Ubuntu 24.04.2; guest VM 4 vCPU, 8 GB, KVM |

### Policies

| Policy | Groups (data sharing one handle) | Handles incl. GC | Role |
|---|---|---|---|
| `single` | everything in one group | 2 | baseline |
| `single4` | one group + 2 empty handles | 4 | control for `lan3` |
| `single6` | one group + 4 empty handles | 6 | control for `lan` |
| `lan` | WAL / L0–L3 / L4 / L5+ / MANIFEST | 6 | Lan et al. level-based placement |
| `lan5` | {WAL, MANIFEST} / L0–L3 / L4 / L5+ | 5 | variant: MANIFEST handle removed |
| `lan3` | {WAL, MANIFEST, L0–L3} / L4 / L5+ | 4 | variant: 3 groups |

- **Handle cost** = WAF_single6 / WAF_single − 1
- **Placement gain** = 1 − WAF_lan / WAF_single6

Both are indirect measures based on the control policies. The ranking and the `lan` → `lan5` → `lan3` comparisons are measured directly.

### WAF by policy (lab server, mean of 2–3 runs)

| Utilization | single | lan | single6 | single4 | lan3 | lan5 |
|---|---|---|---|---|---|---|
| 70% | 2.665 | 2.375 | 2.773 | 2.704 | 2.342 | – |
| 85% | 4.482 | 4.628 | 4.945 | 4.691 | 4.677 | – |
| 93% | 7.678 | 8.127 | 9.116 | 8.304 | 7.577 | 7.726 |

## What I built

- **FEMU changes**
  - A mode that puts every RUH in Initially Isolated (II) mode.
  - A per-RUH log of host writes, valid data and invalid-PID writes.
  - Files: `hw/femu/bbssd/ftl-fdp.c`, `ftl-geom.c`, `hw/femu/nvme-admin.c`, `nvme-io.c`, `femu-props.c`, the FDP docs in `hw/femu/docs/`, and a qtest in `hw/femu/tests/qtest/femu-test.c`.
- **TorFS patches** (`exp/fdp_pilot/patches/`)
  - `torfs_force_pid.patch` sends all writes to one PID (`single`, `single4`, `single6`).
  - `torfs_pid_map.patch` remaps PIDs with `TORFS_PID_MAP` (`lan3`, `lan5`).
- **Experiment harness** (`exp/fdp_pilot/`)
  - Build, calibration and run scripts.
  - A host loop that restarts FEMU for every run, so each run starts on a fresh SSD.
  - `runcheck.py`, which marks a run invalid if any check fails, including: options actually applied, no invalid-PID writes, completed operation count, no L6 data or L6 compaction, and phase boundaries and counter order.
  - `pilot.py`, which checks the device and PID setup, summarizes results and applies the judgement rules.
  - Unit tests for the harness (`test_*.py`).
- **Analysis**
  - `results/femu_pilot_gc90/gc_decay.py` splits GC copies into the first move (data RUH → GC RUH) and re-copies inside the GC RUH.
  - The split matches the device counters within 0.02%.
- **Pre-registered rules**
  - The judgement rules and the predictions for `lan3` and `lan5` were written down before those runs and not changed afterwards.
  - Prediction-vs-result notes are in `exp/fdp_pilot/results/femu_pilot_gc90/README.md`.

### Why GC 90/99 instead of FEMU's default 75/95

In a preliminary 70% run with FEMU's default 75/95 (secondary PC), background GC kept about 52 RUs free, more than the 19-RU over-provisioning. That left only about 14 free RUs for `single` and about 10 for `lan`, and `lan`'s WAF was 12.2% higher. The same run showed two more problems: the space formula missed TorFS metadata (actual utilization 75.9% instead of 70%), and with a 1× overwrite the valid data kept growing until the end.
Before any reported run, GC was switched to 90/99 (following WARP), 2 GiB of metadata was added to the space formula, and the overwrite was doubled to 2×. With 90/99, the device did not stall even when filled to 100%.

## Repository layout

```
exp/fdp_pilot/
  00_build.sh          # build db_bench with TorFS (femu / femu-map)
  01_pc_calibrate.sh   # space calibration without FEMU
  02_femu_run.sh       # one run inside the guest
  03_host_loop.sh      # host: start FEMU -> run -> copy results -> stop, per run
  femu/start_femu.sh
  lib/                 # shared run helpers, db_bench arguments, line-buffer tool
  config.env           # policies, utilization targets, judgement thresholds
  pilot.py             # device check, summary and judgement
  runcheck.py          # per-run validation
  test_*.py            # unit tests for the harness
  patches/             # TorFS PID patches
  results/
    femu_pilot_gc90/   # reported results (lab/ = lab server, pc2/ = secondary PC), README with the merged tables
    femu_pilot/        # preliminary 70% runs with GC 75/95 (not used for judgement)
    pc_calib*/         # space-formula calibration
  README.md, SETUP_NOTES.md
hw/femu/               # FEMU source (FDP changes listed above)
```

The step-by-step setup is in `exp/fdp_pilot/README.md` and `exp/fdp_pilot/SETUP_NOTES.md` (in Korean).

## Limitations

- **Repetitions:** 2–3 runs per configuration on one server, with no statistical test.
- **Steady state:**
  - No run reached steady state: WAF still differed by 5–14% between the middle and last thirds.
  - The 70% gain shrank within each run, so the exact crossover point depends on the measurement window.
- **Scope:**
  - FEMU's II model, with uniform random overwrites only.
  - FEMU opens an RU for every configured handle from the start, and one RU is about 1.5× larger relative to user capacity than on the device in Lan et al.
  - Real FDP SSDs may behave differently.
- **Indirect measures:** handle cost and placement gain depend on the control design.
- **Mixed comparisons:**
  - `lan5` was always compared against `lan` runs from other batches; `lan3` was also compared within the same batch.
  - `lan3` and `lan5` used a separately patched build (`db_bench_torfs_map`) that no `lan` run used.
  - `lan3` changes both the number of open RUs and which data is merged, so the two effects are not fully separated.
- **Open question:** why placement gain was small at 85% (0.30% with three groups) is not explained, although it reproduced across runs.

## References

1. Lan et al. *FDP: The Data Placement Promise of Modern NVMe SSDs.* arXiv:2610.02676, 2026.
2. Li et al. *The CASE of FEMU: Cheap, Accurate, Scalable and Extensible Flash Emulator.* FAST'18.
3. Song et al. *Characterizing and Emulating FDP SSDs with WARP.* FAST'26.
4. Moon et al. *eBPF-Driven Adaptive Lifetime-Aware Data Placement for Shared FDP SSDs.* arXiv:2611.06461, 2026.
5. Oh et al. *MiDAS: Minimizing Write Amplification in Log-Structured Systems through Adaptive Group Number and Size Configuration.* FAST'24.

## Acknowledgements and license

- Built on [FEMU](https://github.com/MoatLab/FEMU) (v10.1), whose original README is kept as `README.femu.md`.
- Uses the FDP implementation from WARP and the RocksDB level-hint patch from Lan et al.
- Thanks to a labmate who ran the secondary-PC runs.
- FEMU and QEMU are licensed under GPL-2.0; see `LICENSE` and `COPYING`.
