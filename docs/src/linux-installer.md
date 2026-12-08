# Linux .deb installation

## Install and configure

The private amd64 `.deb` installs the command at `/usr/bin/s3drive` and the
session helper at `/usr/lib/s3drive/linux-session.py`. Use a package from a
trusted build and compare its SHA-256 against the separately supplied build
record before installing. The package is unsigned.

```bash
sudo apt install ./s3drive_0.1.0-1_amd64.deb
s3drive --version
dpkg --verify s3drive
```

As the mounting user, copy the example config and edit the bucket, region,
endpoint and credential profile for your source. Keep the mountpoint empty.

```bash
install -d -m 0700 "$HOME/.config/s3drive" "$HOME/S3Drive"
cp -in /usr/share/doc/s3drive/config.example.toml "$HOME/.config/s3drive/drive.toml"
chmod 0600 "$HOME/.config/s3drive/drive.toml"
s3drive config-check "$HOME/.config/s3drive/drive.toml"
s3drive mount "$HOME/.config/s3drive/drive.toml" "$HOME/S3Drive"
```

`config-check` validates the file offline. Follow the [Linux mount guide](linux-mount.md)
for credential configuration and access checks. If you enable caching or durable
writes, place the application's private state directory outside the mounted tree
on a [supported local filesystem](#troubleshoot).

### Start at sign-in

First stop the foreground mount. Run this as the mounting user to register XDG
desktop startup and optionally add a hook to the profile your login shell reads.

```bash
/usr/lib/s3drive/linux-session.py install default \
  --executable /usr/bin/s3drive \
  --config "$HOME/.config/s3drive/drive.toml" \
  --mountpoint "$HOME/S3Drive" \
  --shell-profile "$HOME/.profile"
/usr/lib/s3drive/linux-session.py start default
/usr/lib/s3drive/linux-session.py status default
```

See [startup and sessions](startup-and-sessions.md) for SSH behavior and how to
choose a login profile. Registration requires no systemd service.

## Upgrade, downgrade or remove

Close applications using the drive. Stop each user's registered supervisor
with `linux-session.py stop default` before running `sudo apt install ./<new-package>.deb`
(substitute the filename). Start it after the upgrade. A mount left running
keeps the executable it started with. A fresh start loads the installed binary
at `/usr/bin/s3drive`. Each registration has its own copy of the helper, so use
`remove` and repeat `install` to pick up a new helper.

dpkg permits downgrades. An older binary can refuse a newer database schema.
Keep any existing state and do not delete or reinitialize it to bypass that refusal.

Each mounting user should remove their startup registration before uninstalling
the package. This stops the supervisor and removes its desktop entry and login
hook. Use the actual registration name in place of `default`.

```bash
/usr/lib/s3drive/linux-session.py remove default
sudo apt remove s3drive
```

dpkg removes package-owned files. User configuration, credentials, state,
staged data and unrelated files stay in place. If the package was removed first,
the saved manager can still stop and remove the registration.

```bash
python3 "${XDG_STATE_HOME:-$HOME/.local/state}/s3drive/default/manager.py" remove default
```

### Troubleshoot

- **Mount fails before startup.** Check access to `/dev/fuse` and run
  `command -v fusermount3`. Use the ordinary account that owns the empty
  mountpoint. The [mount guide](linux-mount.md) covers clean teardown.
- **Private state is refused.** Use an account-owned `0700` state directory.
  Its ancestors must be controlled by your account or root and protected from
  replacement by other users. A root-owned sticky directory such as `/tmp`
  meets the ancestor check. Use ext4, Btrfs, XFS or F2FS for durable staging.
  Overlay, network and FUSE filesystems are refused for local state. tmpfs
  can host a clean cache only.
- **Autostart fails after removal or an upgrade.** Inspect `session.log` under
  the registration directory. A missing installed executable is logged on each
  of up to four launch attempts. Use the copied manager to stop or remove an
  orphaned registration.

## Implementation and acceptance

L0 research and L1 recipe evidence are recorded below. The install lifecycle,
installed native gates and operator guide are implemented as of 2026-12-08.
Acceptance requires the local gate and exact-source hosted results for the
changed job and the existing jobs. Physical MX sign-in, reboot and SSH checks
remain separate, as do live provider acceptance and public distribution.

The reviewed candidate `d723e452715d75e3505a045e0ea3890b4e9f3164` passed all
11 hosted jobs on 2026-12-08. The review matched all 843 tracked files to the
GitHub source archive, checked the complete job logs and all six artifact
digests, and matched 35 Windows observations to their recorded fixtures. The
workspace passed 1,146 Linux and 1,138 Windows tests. The full local gate also
passed with `RUST_TEST_THREADS=2 CARGO_BUILD_JOBS=2`. The five failures from
the earlier local run cleared with the original test deadlines and assertions.
[Candidate CI](https://github.com/marshallr12/s3drive/actions/runs/48126367342)

The candidate's two `s3drive_0.1.0-1_amd64.deb` builds from the same release
binary matched byte for byte. Their SHA-256 was
`8927a5ab1af2cdab72e1efb7304de692a8828cbb3026eb4f92492dc9ac9ebc8b` and the
ELF required glibc symbols through 2.34. The Ubuntu VM passed the installed
kernel, Git recovery, no-systemd startup and live removal tests. The pinned
Debian 12 and 13 containers passed the package lifecycle with their filesystem
and ownership checks in force. Each lifecycle removed exactly 819 owned paths
and preserved the fixture's user data. The merge has its own independent CI.
[Linux package job](https://github.com/marshallr12/s3drive/actions/runs/48126367342/job/147690328492)

During testing on 2026-12-08, the debug CLI in a fresh Debian 13 container
failed to construct the AWS SDK's TLS client without a system CA store. The
package now depends on `ca-certificates`. The resolved `aws-smithy-http-client` 1.5.0 loads native
roots at client construction, including for the isolated HTTP loopback fixture.
[TLS client source](https://docs.rs/crate/aws-smithy-http-client/1.5.0/source/src/client/tls/rustls_provider.rs)

The 2026-12-08 workstation preflight used the pinned Debian 12 and 13 images,
debug binaries and a fast-compression package fixture. Both unprivileged runs
passed the installed read-only FUSE suite (341 requests each), Git application
saves and interrupted remount, and no-systemd startup. Both removed 819 owned
paths across removal and purge while preserving the user config, database,
synthetic dirty sentinel and an unowned file. The mount survived replacement
and removal of its executable. The copied helper survived upgrade, logged four
launch attempts after removal and could remove the orphaned registration.
`procps` supplies `kill` for the test harness and is installed only after the
APT dependency check. The Ubuntu host passed the release package lifecycle at
`fffdd05`, including two byte-identical packages from the real release binary.
Its Debian containers refused the state directory because the bind-mounted
parent belonged to the runner's UID and the container user had a different UID.
The container test account now uses the bind owner's UID so the runtime's
ancestor checks still apply.
[Hosted run 48119510163](https://github.com/marshallr12/s3drive/actions/runs/48119510163/job/147665943587)

At `03ca681`, the workstation built the locked Debian 12 release CLI and made
two byte-identical xz packages. Both pinned Debian containers passed the complete
installed suite with that package, including with an account UID of 1001.
The hosted Ubuntu kernel passed the native suite at `03ca681` and `d6a86b5`.
Both nested containers in the `d6a86b5` run successfully initialized durable
state, then reported `fusermount3: mount failed: Permission denied`. The
precise host policy causing that denial remains unverified. The hosted job now
runs the native suite on the Ubuntu VM and the offline lifecycle in both Debian
containers. A FUSE-capable workstation can run the same Debian native fixtures
with `scripts/test-linux-deb.sh --native-fixtures` after the four positional
arguments. [Hosted diagnostics](https://github.com/marshallr12/s3drive/actions/runs/48123941094/job/147681745677)

## Target platform

The user's requirement is **MX Linux without systemd** ([startup design](startup-and-sessions.md)).
Researched 2026-11-30 (secondary sources, **unverified against MX's own release notes**):
MX 23 is based on Debian 12 "bookworm"; MX 25 "Infinity" (November 2025) is
based on Debian 13 "trixie", ships systemd by default and offers sysvinit ISOs
for the Xfce and Fluxbox editions only. One Habr report contradicts the
systemd-default reading.
[The Register, MX 25 release](https://www.theregister.com/2025/11/13/mx_linux_25_infinity_released/),
[The Register, MX 25 init split](https://www.theregister.com/2025/08/06/debian_13_mx_25/),
[Linuxiac, MX 25 release](https://linuxiac.com/mx-linux-25-officially-released-with-debian-13-base/),
[alternativeTo summary](https://alternativeto.net/news/2025/11/mx-linux-25-infinity-debuts-with-debian-13-kde-wayland-systemd-sysvinit-options),
[Habr](https://habr.com/ru/news/964870/).

**Baseline:** build once against Debian 12 / glibc 2.36, which is expected to
run on both MX 23 and MX 25. Test-install on Debian 12 and Debian 13 containers.
The package must contain nothing that depends on systemd. The only earlier
evidence is a local *debug* binary at `e51f737` requiring GLIBC_2.34 or older
([observation](evidence/linux-runtime-baseline-20261018.json)); the release
artifact must be re-measured.

## Package contract

| Item | Proposal |
| --- | --- |
| Name / arch | `s3drive`, `amd64` |
| Version | Workspace version plus Debian revision, e.g. `0.1.0-1`; builder refuses a binary whose `--version` differs |
| Payload | `/usr/bin/s3drive`; `/usr/lib/s3drive/linux-session.py` (mode 0755); `/usr/share/doc/s3drive/` with `copyright` (DEP-5), README, `linux-mount.md`, `startup-and-sessions.md`, `managed-bootstrap.md`, `THIRD-PARTY-NOTICES.md`, per-crate notices, a source/digest manifest and an example config with every default entry commented out |
| Depends | `libc6 (>= <max GLIBC symbol>)` and `libgcc-s1` derived from ELF requirements, `ca-certificates` for native TLS roots, `fuse3` for `fusermount3`, and `python3 (>= 3.9)` for the helper |
| Maintainer scripts | None in the first cut. No systemd units, init scripts, `/etc` conffiles, udev rules, module loading, group edits, setuid bits, PATH edits beyond `/usr/bin`, credential or state creation |

The current ELF needs no `libfuse`; the mount uses the `fusermount3` helper.
Phase L0 confirmed this against the resolved `fuser` 0.18.0 source; see
[L0 findings](#l0-findings).

### Upgrade, removal and downgrade (dpkg differs from MSI)

- **Live mounts.** dpkg replaces `/usr/bin/s3drive` by rename; a running mount
  keeps executing the old inode. The package must **not** stop, kill or unmount
  anything. Users should stop supervisors cleanly before upgrading; the gate
  proves that a live mount and a dirty sentinel survive both upgrade and removal.
- **Version skew.** A supervisor restarted after upgrade runs the new binary.
  Store schema changes stay explicit application operations; a newer database
  is already refused by an older binary.
- **Downgrade.** dpkg allows downgrade with only a warning (apt asks first).
  Decided 2026-11-30: no `preinst`; unlike the MSI the package does not refuse
  downgrades, and an older binary still refuses a newer state database.
- **Session helper copy.** `linux-session.py install` copies itself to
  `${XDG_STATE_HOME}/s3drive/<name>/manager.py` and records the executable path.
  Registrations therefore survive package upgrades with a **frozen helper**
  and a stable `/usr/bin/s3drive` path. A helper fix reaches an existing
  registration only by `remove` then `install`. Package removal leaves per-user
  autostart entries and login hooks, which then fail and log through the
  supervisor's bounded retry. Debian packages must not edit home directories,
  so the documented order is: each user runs `remove`, then the package is removed.
  Both behaviors are tested, not just documented.

## Build recipe

New `scripts/build-linux-package.py`, analogous to `build-windows-installer.py`:

1. Refuse a dirty tracked checkout, a binary/workspace version mismatch, unsafe
   or symlinked notice sources and an existing output path; write only outside
   the repository.
2. Collect notices from `cargo metadata --locked --filter-platform
   x86_64-unknown-linux-gnu`. Factor `collect_notices` and its provenance
   fallback out of the Windows builder into a shared module; the Windows
   installer job must then re-pass unchanged.
3. Read the ELF with `readelf --version-info --dynamic`; **fail if any
   GLIBC_ symbol is newer than 2.36** and derive the `libc6` floor.
4. Stage the tree, then run `dpkg-deb --root-owner-group -Zxz --build` with
   `SOURCE_DATE_EPOCH` set to the commit time. `--root-owner-group` and
   `SOURCE_DATE_EPOCH` timestamp clamping are documented in local `man dpkg-deb`
   (dpkg 1.21.23, read 2026-11-30). Compression is pinned because a distribution's
   default may differ (unverified).
5. Emit a JSON manifest: commit/tree, toolchain, target, lockfile digest, every
   payload's SHA-256/size/mode and the `.deb` digest. `--test-older-version
   0.0.9` builds the same binary as an older fixture, as the MSI job does.

The release binary is built **inside a digest-pinned `debian:12` container** on
`ubuntu-latest` with the pinned Rust 1.99.1, never on the host. The host's
newer glibc headers can raise symbol versions through bundled C code such as
SQLite; the step 3 check enforces the baseline either way.

## Phases

Each phase leaves a buildable tree, passes `bash scripts/gate.sh` and needs
terminal exact-source CI with full log review. Existing Linux/Windows/native/
startup/installer/book jobs remain required and unchanged.

| Phase | Work | Acceptance |
| --- | --- | --- |
| **L0 — spikes** | On a throwaway hosted job: whether `/dev/fuse` mounts work inside Docker with `--device /dev/fuse --cap-add SYS_ADMIN`; `dpkg-deb` default compression on the runner; `fuser` 0.18.0 runtime needs from resolved source; Debian 12 container build time | Recorded findings with dates. If container FUSE fails, L3 mounts on the host only |
| **L1 — recipe** | Shared notice module, `build-linux-package.py`, portable `test-linux-packaging.py` | Portable tests: dirty/version/symlink/oversize refusals, control rendering, symbol-floor derivation (including a >2.36 rejection vector), exact payload list and modes, two builds of one input byte-identical on the same runner. Windows installer job re-passes |
| **L2 — install lifecycle** | New `linux-package` CI job; fresh digest-pinned `debian:12` and `debian:13` containers | `apt-get install --simulate` recorded; `apt install ./s3drive.deb` resolves only declared dependencies; `dpkg -V` clean; `--version`/`--help`, offline `config-check` and durable `init-state` from `/usr/bin`; 0.0.9 → current upgrade; downgrade behavior recorded (dpkg default, no `preinst`); `dpkg -r` and `--purge` remove only owned paths (filesystem diff) while config, a database, a dirty-data sentinel and an unknown file are preserved; no systemd/init files in the payload |
| **L3 — installed native** | Install the `.deb` on the runner host with real `/dev/fuse` and use the packaged-CLI and packaged-helper hooks | Read-only `linux_mount` gate, Git save/replace/rename/delete with interrupted cold remount, no-systemd startup, live mount and dirty sentinel survival, frozen helper and orphan cleanup. Also exercise Debian containers where the host allows FUSE |
| **L4 — documentation** | Install/upgrade/removal/troubleshooting guide replacing this proposal; update [platform integration](platform-integration.md) release gate | Book builds, link check passes; exact candidate and merged-main CI independently reviewed |

The Ubuntu host proves that the installed artifact mounts through the real
kernel. It does not prove MX behavior; Debian containers prove package
mechanics, not sign-in, reboot or SSH lifetime.

## L0 findings

Recorded 2026-11-30. Hosted results come from the throwaway spike workflow
(`.github/workflows/linux-package-spike.yml` and `scripts/linux-package-spike.sh`,
added in `b4ebc17` and deleted after these findings were recorded). Spike runs:
[46479301218](https://github.com/marshallr12/s3drive/actions/runs/46479301218) at `b4ebc17`,
[46480654567](https://github.com/marshallr12/s3drive/actions/runs/46480654567) at `06fb132`,
[46482324291](https://github.com/marshallr12/s3drive/actions/runs/46482324291) at `bcaff95`;
all three logs were read in full. Each probe prints its own result and the job
stays green by design, so job status alone is not evidence.

- **Runner.** `ubuntu-latest` was Ubuntu 26.04.1 LTS, kernel 7.0.0-1018-aws,
  dpkg-deb 1.23.7, Docker 29.4.2, Python 3.14.4 and
  `kernel.apparmor_restrict_unprivileged_userns = 1`. The pinned `debian:12`
  image has glibc 2.36-9+deb12u14 and dpkg-deb 1.21.23; `debian:13` has glibc
  2.41-12+deb13u5 and dpkg-deb 1.22.22.
- **dpkg-deb default compression.** On the runner host, `control.tar.zst` and
  `data.tar.zst`; inside both Debian images, `xz`. The recipe therefore pins
  `-Zxz -z6` and also `--threads-max=1` (dpkg ≥ 1.21.9), so multi-threaded xz
  cannot make the output depend on the CPU count.
- **Debian 12 container build.** A cold `cargo test -p s3drive-cli --test
  linux_mount --release --locked --no-run` with Rust 1.99.1 took 268, 375 and
  300 seconds of wall time across the three runs, including apt and rustup.
  The apt set `ca-certificates curl gcc g++ libc6-dev make pkg-config cmake
  perl` is sufficient; it was not proven minimal.
- **Release ELF.** `NEEDED` is `libgcc_s.so.1`, `libm.so.6`, `libc.so.6` and
  `ld-linux-x86-64.so.2`. The highest symbol version is `GLIBC_2.34`, within the
  2.36 baseline, so the derived dependency is `libc6 (>= 2.34)`. The `.comment`
  section records `rustc version 1.99.1 (58cf8f9c3 2026-10-13)`, GCC 12.2.0
  (Debian 12) and LLD 23.1.1, which the build manifest records as the toolchain.
- **L1 recipe on the real ELF.** Two builds on one runner were byte-identical
  (`cmp`), with `Depends: libc6 (>= 2.34), libgcc-s1, fuse3, python3 (>= 3.9)`.
  The digest differs between source commits because the build manifest records
  the commit.
- **FUSE inside Docker.** The read-only kernel test
  (`actual_kernel_mount_reads_pagination_revisions_and_teardown`) was run from
  the container-built test binary:

  | Variant (`--device /dev/fuse --cap-add SYS_ADMIN` unless noted) | Result |
  | --- | --- |
  | No device or capability (control) | `/dev/fuse` absent; mount fails |
  | Docker's default AppArmor profile, root or non-root | `mount()` returns `EACCES`; no `fusermount3` fallback |
  | `apparmor:unconfined`, overlay `/tmp`, non-root, Debian 12 | Mount and reads pass; durable state correctly refuses overlayfs |
  | `apparmor:unconfined`, tmpfs `/tmp`, **non-root, Debian 12** | **Passed**: 341 read-only S3 requests, SIGTERM teardown and cache |
  | `apparmor:unconfined`, tmpfs `/tmp`, non-root, Debian 13 | Mount and reads pass; state refuses "ancestor permits other accounts to replace entries" |
  | `apparmor:unconfined`, root, Debian 12 or 13 | Mount and reads pass; process did not exit within 10 s after SIGTERM during an in-flight read |

  Conclusion: kernel FUSE works in a container only with AppArmor unconfined,
  plus a non-overlay state filesystem. L3 can run container mounts as a
  non-root user, Debian 12 first, but the host runner remains the primary
  installed-mount proof. Two observations were open at L0:
  the Debian 13 non-root ancestor refusal and the root-in-container SIGTERM
  timeout, where root takes fuser's direct `mount(2)` path instead of
  `fusermount3`. Product use is non-root. On 2026-12-08 a reproducer in the
  pinned Debian 13 image confirmed `su` set umask `0002`, creating a `0775`
  parent and triggering the ancestor refusal. Making the parent `0700` let the
  same CLI initialize schema 50 there. The installed suite sets umask `0077`
  after switching users. The original root signal observation remains open.

- **`fuser` runtime needs (resolved source).** The `fuser` 0.18.0 crate was
  downloaded and its SHA-256 `b82b6597…baecfd` matches `Cargo.lock`. S3Drive
  enables no `fuser` features (`cargo tree -e features -i fuser`), so
  `build.rs` selects `fuser_mount_impl="pure-rust"` on Linux and links no
  libfuse. `fuse_mount_pure` tries a direct `mount(2)` first, which succeeds
  only with `CAP_SYS_ADMIN`, and otherwise runs the setuid helper:
  `FUSERMOUNT_PATH`, then `fusermount3`, `fusermount`, `mount_fusefs` on
  `PATH`, then `/sbin` and `/bin`. `AutoUnmount` forces the helper, but
  `s3drive-fuse` does not set it (`crates/s3drive-fuse/src/linux.rs`). An
  unprivileged user therefore needs `fusermount3` from Debian's `fuse3`, and
  no libfuse library.
- **Notice coverage.** The accepted Windows collector, run per package over
  `cargo metadata --locked --filter-platform x86_64-unknown-linux-gnu`, accepted
  all 285 resolved packages, including the existing pinned fallbacks, with no
  refusal (locally with `--offline`, and in each hosted spike run).
- **Base images.** `debian:12` resolved to index digest
  `sha256:1d04200c2ece1d4d75a2a6f8e11ebce7d86a2ae28b34bb2c9cbb3ee9f4953e75` and
  `debian:13` to `sha256:3cda3ca472ce45507a5109c6a3907093e24d9ae67d55954c9a07a45665dafba2`
  (Docker Hub registry API, 17:57 UTC).

## L1 status

Implemented 2026-11-30 on `claude/linux-package-l0-l1`, with hosted candidate
results at `06fb132` in [CI run 46480654707](https://github.com/marshallr12/s3drive/actions/runs/46480654707).
This is not acceptance: the branch head still needs its own complete CI review.

- `scripts/package_notices.py` now holds notice collection for both builders.
  Every function takes the workspace root explicitly. `build-windows-installer.py`
  keeps same-named wrappers, so `test-installer-packaging.py` is unchanged.
  The old and new collectors produced identical inventories and byte-identical
  notice packets over all 285 Linux packages. The `windows-installer` job
  re-passed at `06fb132`, including its full install, upgrade, rollback,
  downgrade-refusal and uninstall acceptance (`user_data: unchanged`).
- `scripts/build-linux-package.py` implements the [build recipe](#build-recipe)
  with these differences from the proposal:
  - The build manifest is installed as `usr/share/doc/s3drive/build-manifest.json`.
  - `DEBIAN/md5sums` is generated, so `dpkg --verify` has checksums.
  - The example config is the new `packaging/linux/config.example.toml`: required
    entries are live placeholders and every defaulted entry is commented out
    with its in-code default. A CLI test runs `config-check` on it both as
    shipped and with every default uncommented.
  - The toolchain is read from the ELF `.comment` section.
  - Any `NEEDED` library outside an allowlist (glibc, `libgcc_s`) is refused,
    as is a non-numeric GLIBC version such as `GLIBC_PRIVATE`.
- `scripts/test-linux-packaging.py` has 16 portable tests. A new `linux-package`
  CI job runs them and the installer tests. The byte-identical test builds a
  **stub** payload; the real ELF path was proven only by the L0 spike above. L2
  grows this job into the Debian 12 build and install lifecycle.
- The local `bash scripts/gate.sh` passed (exit 0) on 2026-11-30 against the
  L1 code (`06fb132`) with documentation edits in progress. It covered the
  full workspace tests, clippy, docs and mdBook tests. This differs from the
  October overlayfs/tmpfs failures noted in `HANDOFF.md`. Hosted logs remain
  the acceptance evidence.

## Separate gates after L4

- Physical MX acceptance (needs host authorization): install, sysvinit sign-in
  autostart, reboot, later SSH and tmux access, upgrade and removal on disposable data.
- Live Wasabi acceptance under the bounded [beta plan](beta-completion.md#4-real-use-beta-and-packaging).
- Public release: GPL source obligations, signing, a repository, and an
  actual-older-release migration test (the 0.0.9 same-binary fixture proves
  packaging mechanics only, never migration).

## Decisions (owner, 2026-11-30)

1. **Format:** amd64 `.deb`. The per-user tarball is not pursued.
2. **Maintainer field:** the owner's name with the GitHub noreply address,
   `Marshall Rosenstein <10648043+marshallr12@users.noreply.github.com>`, so no
   personal email enters the public repository or any package.
3. **Downgrade:** dpkg's default; no `preinst` and no maintainer scripts in the
   first cut. The binary's existing refusal of a newer state database protects
   data. L2 records the observed downgrade behavior.
4. **MX release:** not yet known. The Debian 12 / glibc 2.36 baseline stands and
   the release is confirmed at physical MX acceptance.
