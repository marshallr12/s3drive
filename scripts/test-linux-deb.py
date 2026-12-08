#!/usr/bin/env python3
"""Verify the installed Debian package lifecycle in the disposable test root."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time

CLI = Path("/usr/bin/s3drive")
HELPER = Path("/usr/lib/s3drive/linux-session.py")
DOCS = Path("/usr/share/doc/s3drive")
MANIFEST = DOCS / "build-manifest.json"
NAME = "deb-acceptance"
CONFIG = """version=1
mode='read-only'
[[sources]]
alias='docs'
bucket='deb-fixture'
region='us-east-1'
endpoint='http://127.0.0.1:1'
allow_http_loopback=true
path_style=true
profile='deb-fixture'
"""


def run(*args, capture=False, timeout=90, **kwargs):
    result = subprocess.run(list(map(str, args)), text=True, check=True, timeout=timeout,
                            stdout=subprocess.PIPE if capture else None, **kwargs)
    return result.stdout.strip() if capture else None


def fingerprint(path):
    info = path.stat()
    return (info.st_dev, info.st_ino, info.st_mtime_ns, stat.S_IMODE(info.st_mode),
            hashlib.sha256(path.read_bytes()).hexdigest())


def package_contents(archive):
    fields = {name: run("dpkg-deb", "--field", archive, name, capture=True)
              for name in ("Package", "Version", "Architecture", "Depends")}
    assert fields["Package"] == "s3drive" and fields["Architecture"] == "amd64", fields
    dependencies = {term.split()[0] for term in fields["Depends"].split(",")}
    assert {"libc6", "libgcc-s1", "ca-certificates", "fuse3", "python3"} == dependencies, fields
    with tempfile.TemporaryDirectory() as control:
        run("dpkg-deb", "--control", archive, control)
        assert {p.name for p in Path(control).iterdir()} == {"control", "md5sums"}
    return fields["Version"]


def installed(version, fixture):
    assert run("dpkg-query", "-W", "-f=${Status} ${Version}", "s3drive", capture=True) == (
        "install ok installed " + version)
    assert not run("dpkg", "--verify", "s3drive", capture=True), "installed payload failed dpkg verification"
    manifest = json.loads(MANIFEST.read_text())
    assert manifest["package_version"] == version and manifest["test_fixture"] is fixture, manifest
    files = {Path("/") / path for path in manifest["files"]} | {MANIFEST}
    assert {CLI, HELPER, DOCS / "copyright", DOCS / "config.example.toml"} <= files
    assert all(path in {CLI, HELPER} or DOCS in path.parents for path in files), files
    directories = {parent for path in files for parent in path.parents}
    listed = {Path(path) for path in run("dpkg-query", "-L", "s3drive", capture=True).splitlines()}
    assert listed == files | directories, (listed - files - directories, files - listed)
    for relative, expected in manifest["files"].items():
        path = Path("/") / relative
        mode = 0o755 if path in {CLI, HELPER} else 0o644
        assert not path.is_symlink() and path.is_file(), path
        info = path.stat()
        assert (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (0, 0, mode), path
        assert info.st_size == expected["bytes"] and oct(mode) == expected["mode"], path
        assert hashlib.sha256(path.read_bytes()).hexdigest() == expected["sha256"], path
    assert stat.S_IMODE(MANIFEST.stat().st_mode) == 0o644
    return manifest, listed


def system_paths():
    return {Path(base) / entry
            for tree in ("/usr", "/etc")
            for base, dirs, filenames in os.walk(tree)
            for entry in dirs + filenames}


def verify_database(path):
    # The CLI has exited. Inspect the checkpointed database without creating sidecars as root.
    wal = path.with_name(path.name + "-wal")
    assert not wal.exists() or wal.stat().st_size == 0, "closed fixture has an uncheckpointed WAL"
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA user_version").fetchone()[0] > 0


def wait_for(condition, description, seconds=20):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if condition():
            return
        time.sleep(0.1)
    raise AssertionError(description)


class UserFixture:
    def __init__(self, root, user):
        self.root = root
        self.user = user
        account = pwd.getpwnam(user)
        os.chown(root, account.pw_uid, account.pw_gid)
        self.env = dict(HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
                        XDG_STATE_HOME=str(root / "state"), AWS_EC2_METADATA_DISABLED="true",
                        TMPDIR=str(root), PATH="/usr/bin:/bin", LANG="C.UTF-8")
        self.config = root / "drive.toml"
        self.mount = root / "mount"
        self.profile = root / "profile"
        self.registration = root / "state/s3drive" / NAME
        self.manager = self.registration / "manager.py"
        self.entry = root / f"config/autostart/s3drive-{NAME}.desktop"
        self.runtime = self.registration / "runtime.json"
        self.log = self.registration / "session.log"
        self.database = root / "cache/metadata.sqlite3"
        self.dirty = root / "cache/dirty-sentinel"
        for path, content in ((self.config, CONFIG), (self.profile, "# existing settings\n")):
            path.write_text(content)
            os.chmod(path, 0o600)
            os.chown(path, account.pw_uid, account.pw_gid)
        self.run("mkdir", self.mount)

    def run(self, *args, **kwargs):
        # Explicit safe umask for both distros without login/PAM defaults.
        return run("runuser", "-u", self.user, "--", "env", "-i",
                   *(f"{key}={value}" for key, value in self.env.items()),
                   "sh", "-c", 'umask 077; exec "$@"', "deb-fixture", *args,
                   cwd=self.root, **kwargs)

    def initialize(self, version):
        assert self.run(CLI, "--version", capture=True) == f"s3drive-cli {version}"
        assert "init-state" in self.run(CLI, "--help", capture=True)
        self.run(CLI, "config-check", self.config)
        self.run(CLI, "init-state", "--directory", self.database.parent)
        verify_database(self.database)
        self.run("touch", self.dirty)
        self.dirty.write_bytes(b"synthetic unsent data\x00\xff\n")

    def register(self):
        self.run(HELPER, "install", NAME, "--executable", CLI, "--config", self.config,
                 "--mountpoint", self.mount, "--shell-profile", self.profile)
        assert self.manager.read_bytes() == HELPER.read_bytes()
        assert json.loads((self.registration / "startup.json").read_text())["executable"] == str(CLI)

    def manage(self, command, **kwargs):
        return self.run("python3", self.manager, command, NAME, **kwargs)

    def status(self):
        return json.loads(self.manage("status", capture=True))

    def inode(self, path):
        return self.run("stat", "-Lc", "%d:%i", path, capture=True)

    def start(self):
        self.run("sh", self.profile)
        try:
            wait_for(lambda: self.status()["mounted"], "installed supervisor did not mount")
        except AssertionError as error:
            log = self.log.read_text()[-8192:] if self.log.is_file() else "supervisor did not create a log"
            raise AssertionError(f"{error}\n{log}") from error
        pid = json.loads(self.runtime.read_text())["child_pid"]
        executable = f"/proc/{pid}/exe"
        assert self.inode(executable) == self.inode(CLI)
        return executable, self.inode(executable)

    def check_live(self, process):
        executable, inode = process
        assert self.status()["mounted"] and self.status()["supervisor_running"]
        assert self.inode(executable) == inode
        assert self.run("ls", "-A", self.mount, capture=True) == "docs"

    def check_orphan(self):
        self.manage("stop")
        assert not self.status()["mounted"]
        offset = self.log.stat().st_size
        self.run("sh", self.profile)
        wait_for(lambda: "mount executable unavailable; attempt 4/4" in self.log.read_text()[offset:],
                 "orphaned registration did not log its bounded retries", seconds=45)
        wait_for(lambda: not self.status()["supervisor_running"], "orphan supervisor kept running")
        assert not self.status()["mounted"]
        assert self.log.read_text()[offset:].splitlines() == [
            f"mount executable unavailable; attempt {attempt}/4" for attempt in range(1, 5)
        ]


def native_tests(user, fixtures):
    run("apt-get", "install", "-y", "--no-install-recommends", "git", "tmux", "libglib2.0-bin", "procps",
        timeout=180)
    env = ("env", f"S3DRIVE_TEST_PACKAGED_CLI={CLI}", f"S3DRIVE_TEST_PACKAGED_SESSION={HELPER}")
    for binary, test in (
        ("linux_mount", "actual_kernel_mount_reads_pagination_revisions_and_teardown"),
        ("chunk_publication", "hosted_application_git_save_replace_rename_delete_and_interrupted_cold_remount"),
    ):
        (harness,) = [path for path in fixtures.glob(f"{binary}-*") if os.access(path, os.X_OK)]
        listed = user.run(*env, harness, "--ignored", "--exact", "--list", test, capture=True)
        assert f"{test}: test" in listed.splitlines(), listed
        user.run(*env, harness, "--ignored", "--exact", "--nocapture", "--test-threads=1", test, timeout=300)
    startup_test = Path(__file__).resolve().with_name("test-linux-session.py")
    user.run(*env, "python3", startup_test, CLI, timeout=180)


def lifecycle(previous, current, user, fixtures):
    older = package_contents(previous)
    newer = package_contents(current)
    run("dpkg", "--compare-versions", older, "lt", newer)
    old_manifest, _ = installed(older, fixture=True)
    user.initialize(old_manifest["binary_version"])
    unknown = DOCS / "user-owned-note"
    unknown.write_text("Unknown file inside package directory\n")
    watched = [user.config, user.database, user.dirty, unknown]
    if fixtures:
        user.register()
        watched += [user.manager, user.entry, user.profile, user.registration / "startup.json"]
        live = user.start()
    expected = {path: fingerprint(path) for path in watched}

    run("dpkg", "--install", current)
    new_manifest, owned = installed(newer, fixture=False)
    for key in ("source_commit", "source_tree", "binary_version", "files"):
        assert old_manifest[key] == new_manifest[key], key
    if fixtures:
        user.check_live(live)
        assert user.inode(CLI) != live[1], "dpkg did not replace the running executable"
        user.manage("stop")
        native_tests(user, fixtures)
        live = user.start()

    run("dpkg", "--install", previous)
    installed(older, fixture=True)
    if fixtures:
        user.check_live(live)

    before_remove = system_paths()
    run("dpkg", "--remove", "s3drive")
    after_remove = system_paths()
    expected_removed = owned - {Path("/"), Path("/usr"), Path("/usr/bin"), Path("/usr/lib"),
                                Path("/usr/share"), Path("/usr/share/doc"), DOCS}
    assert before_remove - after_remove == expected_removed, (
        before_remove - after_remove - expected_removed, expected_removed - (before_remove - after_remove))
    assert not after_remove - before_remove
    assert not CLI.exists() and not HELPER.exists()
    if fixtures:
        user.check_live(live)
    run("dpkg", "--purge", "s3drive")
    assert system_paths() == after_remove
    query = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Status}", "s3drive"],
                           capture_output=True, text=True, timeout=10)
    assert (query.returncode, query.stdout) in {(1, ""), (0, "not-installed")}, query
    assert {path: fingerprint(path) for path in watched} == expected
    verify_database(user.database)
    if fixtures:
        user.check_orphan()
        user.manage("remove")
        assert not user.manager.exists() and not user.entry.exists()
        assert user.profile.read_text() == "# existing settings\n"
        print("PASS: running inode survived upgrade, downgrade and removal; frozen helper and orphan retries verified")
    print(f"PASS: installed {older}, upgraded to {newer}, downgraded, removed and purged; "
          f"{len(expected_removed)} owned paths removed, config/database/dirty sentinel/unknown file preserved")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("user")
    parser.add_argument("test_root", type=Path)
    parser.add_argument("--native-fixtures", type=Path)
    args = parser.parse_args()
    assert os.getuid() == 0 and pwd.getpwnam(args.user).pw_uid != 0
    directory = Path(tempfile.mkdtemp(dir=args.test_root, prefix="s3drive-deb-"))
    user = UserFixture(directory, args.user)
    try:
        lifecycle(args.previous, args.current, user, args.native_fixtures)
    finally:
        if user.manager.exists():
            user.manage("stop")
            assert not user.status()["mounted"], "preserve live mount directory"
    shutil.rmtree(directory)
    # Remove the unknown fixture file only after proving dpkg preserved it.
    (DOCS / "user-owned-note").unlink()
    DOCS.rmdir()


if __name__ == "__main__":
    main()
