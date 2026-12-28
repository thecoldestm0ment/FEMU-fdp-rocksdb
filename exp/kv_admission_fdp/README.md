# KV FDP pilot: environment only

Isolated setup for a small raw-namespace FDP experiment. Based on the existing
FEMU FDP fork (`972bda708c5675bd4ff95fb6cfc825b0706337c1`), without changing
`hw/femu/` or the existing `exp/fdp_pilot/` experiment. This is **not** a completed
workload/replayer or a measured result. No write/trim smoke test or VM boot has
been performed in the preparation workspace.

## Configuration

`config.json` pins 2 GiB raw / 1536 MiB namespace, 128 × 16 MiB RUs, 4 KiB
pages, 25% OP relative to raw (33.33% relative to namespace), one RG, three
all-II RUHs, host PIDs 0 and 1, and RUH 2 for GC. The fork-specific
`fdp.isolation_mode=2` must not be assumed on upstream FEMU. GC is global
greedy, background/forced watermarks 90/95% (12/6 free RUs at this geometry).
TRIM reset-all and volatile write cache are disabled. The 1 MiB chunk / 128 KiB
command / QD 1 settings are provisional I/O parameters, not observations.
Every subsequent workload policy must keep the same RUH count and geometry.

## 1. Separate source and build environment

On an authorized KVM-capable Linux host, use a fresh checkout rather than
reusing the old experiment's build directory. If a local clone already exists:

```sh
cd /path/to/FEMU-fdp-rocksdb
# Only fetch and create a separate worktree; this does not switch main.
git fetch origin
git worktree add -b exp/kv-fdp-admission-1a ../FEMU-kv-fdp origin/exp/kv-fdp-admission-1a
cd ../FEMU-kv-fdp
```

If there is no local clone, use:

```sh
git clone --single-branch --branch exp/kv-fdp-admission-1a \
  https://github.com/thecoldestm0ment/FEMU-fdp-rocksdb.git FEMU-kv-fdp
cd FEMU-kv-fdp
```

Read `exp/fdp_pilot/SETUP_NOTES.md` for the existing host dependencies and
permission constraints. No automatic installation, sudo, or KVM permission
changes. Ask the machine administrator if required packages/access are missing.
Build in a **new** `build-femu` directory using the existing fork's procedure:

```sh
mkdir build-femu
cd build-femu
../configure --enable-kvm --target-list=x86_64-softmmu \
  --enable-slirp --disable-libnfs --disable-libiscsi --disable-curl
make -j4
cd ..
```

The job count is a conservative suggestion; follow the host's resource rules.
Keep the source revision and binary from the same worktree. Do not use an old
binary just because it has a matching filename.

## 2. Offline check (no VM)

```sh
cd exp/kv_admission_fdp
python3 femu_env.py check
python3 -m unittest discover -s tests -v
```

The output includes the exact device options and derived geometry. Unit tests
exercise config validation, device arguments, no-overwrite launch guards and
mocked read-only FDP log parsing using the existing `fdp_pilot/pilot.py` parsers.
They do not establish hardware/emulator behavior.

## 3. Preflight (no VM, no disk changes)

```sh
export FEMU_BIN="$(realpath ../../build-femu/qemu-system-x86_64)"
export FEMU_GUEST_IMAGE=/absolute/path/to/verified/guest.qcow2
python3 femu_env.py preflight
```

Set `QEMU_IMG` if `qemu-img` is not next to the FEMU binary. Verify authorized
KVM access, enough available RAM (4 GiB guest + 2 GiB media + host/QEMU overhead;
recommend at least 7 GiB available), and the guest's existing nvme-cli FDP
support. Preflight checks device properties from the compiled binary, qcow2
format, local SSH port availability and permissions. A preflight pass does not
prove a VM will boot. SSH uses loopback port 18080 by default; change only the
VM port in the config if occupied.

## 4. Start one fresh VM (explicit action)

```sh
python3 femu_env.py launch --run-dir results/smoke-001
```

The directory must not exist. A new qcow2 overlay backs the OS drive with the
specified guest image; the original image is not overwritten. The FEMU media
uses a fresh anonymous memory backend. No host NVMe passthrough, automatic
file deletion, sudo or storage formatting. Manifest includes Git HEAD, binary
SHA-256, config, command, guest image path and a unique VM UUID. Keep the run
directory private (it contains local paths and the overlay).

The VM runs in the foreground. Use the normal guest shutdown or QMP quit after
checking the VM UUID. Never reuse a failed run directory; retain it for diagnosis.
Use `hw/femu/scripts/femu-stat.py <qmp-socket> --once --json` on the host if the
pinned script supports those options (check `--help`).

## 5. Read-only guest verification

From the guest, use the same source checkout or copy this directory **and** the
existing `exp/fdp_pilot/pilot.py` with its relative path preserved. Identify the
emulated namespace with `nvme list`; do not assume an `/dev/nvme0n1` number.
It must have serial `KVFDP-1A`. Run:

```sh
python3 guest_check.py /dev/nvmeXnY
```

Replace the example with the discovered namespace. The check refuses an
unexpected serial, mounted/partitioned namespace, wrong size, PID mapping,
RUH type, nonzero writes or invalid-PID counter. It uses only Identify,
Get Log and I/O Management Receive (FDP status), not write/format/deallocate.
If device permissions are denied, use an administrator-approved guest access
method; do not blindly modify permissions. A fresh namespace must pass before
any later I/O smoke test. The actual placement-write/partial-DSM/readback test
and controlled workload generation remain a separate implementation step.

## Status

Prepared and checked with offline Python unit tests. Host preflight and actual
VM boot, guest checks and device I/O are pending a KVM-capable host and verified
image. Do not interpret the configuration or fixture values as experimental
measurements. This public branch deliberately contains setup only; unpublished
research design and raw results are not included.
