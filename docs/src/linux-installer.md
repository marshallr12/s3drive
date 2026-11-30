# Linux package plan (proposal)

## Status (2026-11-30)

**Proposal with owner decisions recorded (see [Decisions](#decisions-owner-2026-11-30));
nothing in this page is implemented or accepted yet.** It plans a
private, unsigned amd64 `.deb` that plays the role the [Windows MSI](windows-installer.md)
plays on Windows: a stable installed location for the CLI, session helper,
license and notices, with install/upgrade/removal mechanics proven on standard
hosted runners. The existing private ZIP from `scripts/package-test.py`
([private test packaging](beta-completion.md#private-test-packaging-not-a-public-release))
remains a developer artifact and is not replaced.

Not in scope: public distribution, an apt repository, package or repository
signing, arm64, rpm/AppImage/Flatpak/Snap, automatic startup registration, and
any installation on the user's workstation or MX host. Hosted containers and
runners are not MX acceptance; the physical MX gate stays separate and needs
its own authorization.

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
| Depends | Derived, not hand-written: `libc6 (>= <max GLIBC symbol>)` and `libgcc-s1` from the ELF `NEEDED`/version table; `fuse3` (provides `fusermount3`); `python3 (>= 3.9)` for the helper |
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
| **L3 — installed native** | Install the `.deb` on the runner host (real `/dev/fuse`); add an `S3DRIVE_TEST_PACKAGED_CLI` hook to `linux_mount.rs`, which lacks one | With `S3DRIVE_TEST_PACKAGED_CLI=/usr/bin/s3drive` and `S3DRIVE_TEST_PACKAGED_SESSION=/usr/lib/s3drive/linux-session.py`: read-only `linux_mount` gate, Git save/replace/rename/delete with interrupted cold remount, `test-linux-session.py` no-systemd startup; a live mount and dirty sentinel survive upgrade and removal; frozen-helper and orphaned-registration behaviors as stated above. Inside Debian containers too, if L0 proves FUSE works there |
| **L4 — documentation** | Install/upgrade/removal/troubleshooting guide replacing this proposal; update [platform integration](platform-integration.md) release gate | Book builds, link check passes; exact candidate and merged-main CI independently reviewed |

The Ubuntu host proves that the installed artifact mounts through the real
kernel. It does not prove MX behavior; Debian containers prove package
mechanics, not sign-in, reboot or SSH lifetime.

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
