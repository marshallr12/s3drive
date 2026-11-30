#!/usr/bin/env bash
# THROWAWAY L0 spike for the Linux .deb plan (docs/src/linux-installer.md).
# Runs only on disposable GitHub-hosted runners; it installs packages inside
# containers and must never run on a workstation. Every probe prints a
# "RESULT <name> rc=<n>" line and continues, so one failure hides nothing.
set -uo pipefail

DEB12='debian@sha256:1d04200c2ece1d4d75a2a6f8e11ebce7d86a2ae28b34bb2c9cbb3ee9f4953e75'
DEB13='debian@sha256:3cda3ca472ce45507a5109c6a3907093e24d9ae67d55954c9a07a45665dafba2'
TEST='actual_kernel_mount_reads_pagination_revisions_and_teardown'
RESULTS="${RUNNER_TEMP:?hosted runner only}/spike-results.txt"
BUILD_DEPS='ca-certificates curl gcc g++ libc6-dev make pkg-config cmake perl'

# Record one probe outcome in the results file and the job log.
result() {
  echo "RESULT $1 rc=$2 ${3:-}" | tee -a "$RESULTS"
}

# Refuse to run anywhere except a GitHub-hosted runner.
require_hosted() {
  if [ "${GITHUB_ACTIONS:-}" != true ] || [ "${RUNNER_ENVIRONMENT:-}" != github-hosted ]; then
    echo 'spike refuses to run outside a GitHub-hosted runner' >&2
    exit 2
  fi
}

# Runner facts that bound every other finding.
probe_runner() {
  uname -a; cat /etc/os-release; dpkg-deb --version | head -1; docker version --format '{{.Server.Version}}'
  ls -l /dev/fuse; sysctl kernel.apparmor_restrict_unprivileged_userns 2>&1 || true
  local label image
  for label in deb12 deb13; do
    image=$DEB12; [ "$label" = deb13 ] && image=$DEB13
    docker run --rm "$image" sh -c '. /etc/os-release; echo "$PRETTY_NAME glibc=$(ldd --version | head -1)"; dpkg-deb --version | head -1'
    result "image-facts:$label" $?
  done
}

# Build a trivial package without -Z and report the data member's compression.
probe_compression() {
  local where=$1 out=$RUNNER_TEMP/compression-$1
  mkdir -p "$out/pkg/DEBIAN"
  printf 'Package: probe\nVersion: 1\nArchitecture: all\nMaintainer: probe <probe@invalid>\nDescription: probe\n' > "$out/pkg/DEBIAN/control"
  case $where in
    host) dpkg-deb --root-owner-group --build "$out/pkg" "$out/probe.deb" >/dev/null ;;
    deb12) docker run --rm -v "$out:/w" "$DEB12" dpkg-deb --root-owner-group --build /w/pkg /w/probe.deb >/dev/null ;;
    deb13) docker run --rm -v "$out:/w" "$DEB13" dpkg-deb --root-owner-group --build /w/pkg /w/probe.deb >/dev/null ;;
  esac
  result "dpkg-deb-default-compression:$where" $? "members=$(ar t "$out/probe.deb" 2>&1 | tr '\n' ' ')"
}

# Collect Linux-graph notices with the accepted Windows collector, per package.
probe_notices() {
  rustup toolchain install 1.99.1 --profile minimal >/dev/null
  cargo metadata --locked --format-version 1 --filter-platform x86_64-unknown-linux-gnu > "$RUNNER_TEMP/linux-deps.json"
  python3 - "$RUNNER_TEMP" <<'EOF'
import importlib.util, json, sys
from pathlib import Path
temp = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location('w', 'scripts/build-windows-installer.py')
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
meta = json.loads((temp / 'linux-deps.json').read_text())
resolved = {n['id'] for n in meta['resolve']['nodes']}
refused = []
for p in [p for p in meta['packages'] if p['id'] in resolved]:
    out = temp / 'notices' / (p['name'] + '-' + p['version'])
    out.mkdir(parents=True)
    try:
        m.collect_notices({'packages': [p]}, out)
    except ValueError as error:
        refused.append(f"{p['name']} {p['version']}: {error}")
print(f'resolved={len(resolved)} refused={len(refused)}')
print('\n'.join(refused))
sys.exit(1 if refused else 0)
EOF
  result linux-notice-coverage $?
}

# Cold release build of the CLI and linux_mount test inside digest-pinned Debian 12.
probe_build() {
  local start end
  start=$(date +%s)
  docker run --rm -v "$GITHUB_WORKSPACE:/src" -w /src -e CARGO_TERM_COLOR=never "$DEB12" bash -euo pipefail -c "
    apt-get update -qq && apt-get install -y -qq --no-install-recommends $BUILD_DEPS >/dev/null
    curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal --default-toolchain 1.99.1
    . \$HOME/.cargo/env
    rustc --version
    cargo test -p s3drive-cli --test linux_mount --release --locked --no-run 2>&1 | tail -5
    chmod -R a+rX target"
  local rc=$?
  end=$(date +%s)
  result debian12-cold-release-build "$rc" "seconds=$((end - start)) deps='$BUILD_DEPS'"
  return $rc
}

# Report NEEDED libraries and the highest GLIBC symbol version of the built CLI.
probe_elf() {
  local bin=$GITHUB_WORKSPACE/target/release/s3drive
  readelf --dynamic "$bin" | grep NEEDED
  readelf --version-info "$bin" | grep -o 'GLIBC_[0-9.]*' | sort -uV | tail -3
  result elf-facts $? "max=$(readelf --version-info "$bin" | grep -o 'GLIBC_[0-9.]*' | sort -uV | tail -1) version=$("$bin" --version)"
}

# Build the real .deb twice from the container-built ELF with the L1 recipe and compare.
probe_deb() {
  local out=$RUNNER_TEMP/deb rc
  for n in 1 2; do
    python3 scripts/build-linux-package.py --binary target/release/s3drive \
      --dependencies "$RUNNER_TEMP/linux-deps.json" --output-root "$out-$n"
    result "l1-recipe-build:$n" $?
  done
  cmp "$out"-1/s3drive_*.deb "$out"-2/s3drive_*.deb
  rc=$?
  result l1-recipe-byte-identical "$rc" "sha256=$(sha256sum "$out"-1/s3drive_*.deb | cut -c1-64)"
  dpkg-deb --info "$out"-1/s3drive_*.deb
  dpkg-deb --contents "$out"-1/s3drive_*.deb
  python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); print({k: r[k] for k in ("depends","max_glibc","toolchain","package_version")})' "$out"-1/package.json
}

# Run the read-only kernel mount test in a container with the given user and flags.
mount_variant() {
  local name=$1 image=$2 user=$3; shift 3
  local bin
  bin=$(find "$GITHUB_WORKSPACE/target/release/deps" -maxdepth 1 -type f -executable -name 'linux_mount-*' | head -1)
  timeout 600 docker run --rm "$@" -v "$GITHUB_WORKSPACE:/src:ro" "$image" bash -c "
    apt-get update -qq && apt-get install -y -qq --no-install-recommends fuse3 procps >/dev/null || exit 90
    ls -l /dev/fuse \$(command -v fusermount3); ls -ld /tmp; stat -f -c 'tmp fs=%T' /tmp
    useradd -m tester
    cd /tmp
    if [ $user = root ]; then /src/${bin#"$GITHUB_WORKSPACE"/} --ignored --exact $TEST --nocapture --test-threads=1
    else su tester -c '/src/${bin#"$GITHUB_WORKSPACE"/} --ignored --exact $TEST --nocapture --test-threads=1'; fi" 2>&1 | tail -40
  result "container-mount:$name" "${PIPESTATUS[0]}"
}

# The container FUSE matrix: root/non-root, AppArmor default/unconfined, Debian 12/13, and a control.
probe_mounts() {
  local fuse=(--device /dev/fuse --cap-add SYS_ADMIN)
  local open=(--security-opt apparmor:unconfined)
  # Durable state refuses overlay filesystems, so later variants give /tmp a tmpfs.
  local tmp=(--tmpfs /tmp:rw,exec,nosuid,nodev,size=1g,mode=1777)
  mount_variant control-no-device "$DEB12" root
  mount_variant deb12-root-default-apparmor "$DEB12" root "${fuse[@]}"
  mount_variant deb12-user-default-apparmor "$DEB12" tester "${fuse[@]}"
  mount_variant deb12-root-unconfined-tmpfs "$DEB12" root "${fuse[@]}" "${open[@]}" "${tmp[@]}"
  mount_variant deb12-user-unconfined-tmpfs "$DEB12" tester "${fuse[@]}" "${open[@]}" "${tmp[@]}"
  mount_variant deb13-root-unconfined-tmpfs "$DEB13" root "${fuse[@]}" "${open[@]}" "${tmp[@]}"
  mount_variant deb13-user-unconfined-tmpfs "$DEB13" tester "${fuse[@]}" "${open[@]}" "${tmp[@]}"
  findmnt -no FSTYPE,OPTIONS /tmp || true
}

require_hosted
: > "$RESULTS"
case ${1:?probe name} in
  runner) probe_runner ;;
  compression) probe_compression host; probe_compression deb12; probe_compression deb13 ;;
  notices) probe_notices ;;
  build) probe_build && probe_elf ;;
  deb) probe_deb ;;
  mounts) probe_mounts ;;
  *) echo "unknown probe $1" >&2; exit 2 ;;
esac
cat "$RESULTS" >> "$GITHUB_STEP_SUMMARY"
