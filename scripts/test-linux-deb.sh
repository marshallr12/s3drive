#!/usr/bin/env bash
# Run as root in a disposable Debian container or the GitHub-hosted Linux job.
set -euo pipefail
cd "$(dirname "$0")/.."

previous=${1:?absolute older fixture .deb}
current=${2:?absolute current .deb}
test_user=${3:?ordinary test account}
test_root=${4:?disposable ext filesystem directory}
shift 4

if [[ ! -f /.dockerenv &&
      ( ${GITHUB_ACTIONS:-} != true || ${RUNNER_ENVIRONMENT:-} != github-hosted ) ]]; then
    echo 'Package lifecycle requires a disposable container or GitHub-hosted runner' >&2
    exit 2
fi
test "$(id -u)" = 0
test "$(id -u "$test_user")" != 0
test ! -e /usr/bin/s3drive
test ! -e /usr/lib/s3drive
test ! -e /usr/share/doc/s3drive
test -d "$test_root"
test "$(stat -f -c %T "$test_root")" != overlayfs

export LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive
apt-get update -qq
depends=$(dpkg-deb -f "$current" Depends)
test "$depends" = "$(dpkg-deb -f "$previous" Depends)"
declared=$(apt-get -s --no-install-recommends satisfy "$depends")
planned=$(apt-get -s --no-install-recommends install "$previous")
printf '%s\n' "$planned"
if [[ $planned =~ (^|$'\n')Remv[[:space:]] ]]; then
    echo 'Unexpected package removal in APT plan' >&2
    exit 1
fi

planned_packages() {
    awk '/^Inst / {print $2}' | sort
}

# Check the entire transitive solution with Recommendations disabled.
diff -u <(planned_packages <<< "$declared") \
    <(printf '%s\n' "$planned" | awk '!/^Inst s3drive /' | planned_packages)
apt-get install -y --no-install-recommends "$previous"
python3 scripts/test-linux-deb.py "$previous" "$current" "$test_user" "$test_root" "$@"
