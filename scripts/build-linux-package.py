#!/usr/bin/env python3
"""Build a private, unsigned amd64 .deb from a clean checkout and a Debian 12-built CLI.

See docs/src/linux-installer.md. The package has no maintainer scripts and
installs only /usr/bin/s3drive, /usr/lib/s3drive and /usr/share/doc/s3drive.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import package_notices  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = 's3drive'
ARCH = 'amd64'
REVISION = '1'
MAINTAINER = 'Marshall Rosenstein <10648043+marshallr12@users.noreply.github.com>'
HOMEPAGE = 'https://github.com/marshallr12/s3drive'
TARGET = 'x86_64-unknown-linux-gnu'
GLIBC_BASELINE = (2, 36)
DOC = 'usr/share/doc/s3drive'
DOCS = {'README.md': 'README.md', 'docs/src/linux-mount.md': 'linux-mount.md',
        'docs/src/startup-and-sessions.md': 'startup-and-sessions.md',
        'docs/src/managed-bootstrap.md': 'managed-bootstrap.md',
        'THIRD-PARTY-NOTICES.md': 'THIRD-PARTY-NOTICES.md',
        'packaging/linux/config.example.toml': 'config.example.toml'}
# ELF NEEDED entries the package may depend on, and the Debian package providing each.
SHARED_LIBRARIES = {'libc.so.6': 'libc6', 'libm.so.6': 'libc6', 'libpthread.so.0': 'libc6',
                    'libdl.so.2': 'libc6', 'librt.so.1': 'libc6', 'ld-linux-x86-64.so.2': 'libc6',
                    'libgcc_s.so.1': 'libgcc-s1'}
# The SDK loads native TLS roots, including when constructed for a loopback fixture.
RUNTIME_DEPENDS = ('ca-certificates', 'fuse3', 'python3 (>= 3.9)')
DESCRIPTION = '''Experimental S3-backed FUSE drive (private test build)
 S3Drive mounts S3-compatible buckets as a local filesystem through FUSE,
 with durable local state outside the mounted tree. This private, unsigned
 package installs the CLI, the no-systemd session helper and documentation;
 it creates no services, startup entries, configuration or user data.'''


def run(*args, cwd=ROOT, env=None):
    """Run a build command and return stdout; print its combined output on failure."""
    try:
        return subprocess.check_output(list(map(str, args)), cwd=cwd, env=env, text=True,
                                       timeout=300, stderr=subprocess.STDOUT).strip()
    except subprocess.CalledProcessError as error:
        # Build commands carry no credentials; keep diagnostics for the log.
        print(error.output, file=sys.stderr)
        raise


def version_tuple(version):
    """Parse a numeric major.minor.patch upstream version."""
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise ValueError('package requires a numeric major.minor.patch version')
    return tuple(map(int, version.split('.')))


def package_version(source_version, older=None, hosted=False):
    """Return the Debian version; an older override is a hosted-only upgrade fixture."""
    version_tuple(source_version)
    if older is None:
        return source_version + '-' + REVISION
    if not hosted or version_tuple(older) >= version_tuple(source_version):
        raise ValueError('older version override allowed only for hosted upgrade fixture')
    return older + '-' + REVISION


def check_source(root):
    """Refuse a checkout whose tracked files differ from its commit."""
    if run('git', 'status', '--porcelain', '--untracked-files=no', cwd=root):
        raise ValueError('clean tracked source required')


def check_output_path(output, root):
    """Refuse an output directory inside the checkout or one that already exists."""
    output = output.resolve()
    if output.is_relative_to(root.resolve()):
        raise ValueError('private package output must be outside checkout')
    if output.exists():
        raise ValueError('output directory already exists')
    return output


def check_binary(binary, source_version):
    """Refuse a symlinked or non-regular binary, or one reporting another version."""
    binary = Path(binary)
    if binary.is_symlink() or not binary.is_file():
        raise ValueError('binary must be a regular file')
    if run(binary.resolve(strict=True), '--version') != 's3drive-cli ' + source_version:
        raise ValueError('unexpected binary version')
    return binary


def elf_requirements(readelf_text):
    """Return (sorted NEEDED libraries, highest GLIBC version tuple) from readelf text."""
    needed = sorted(set(re.findall(r'\(NEEDED\)\s+Shared library: \[([^\]]+)\]', readelf_text)))
    versions = set()
    for name in re.findall(r'\bGLIBC_([A-Za-z0-9_.]+)', readelf_text):
        if not re.fullmatch(r'\d+(?:\.\d+)+', name):
            raise ValueError('non-numeric GLIBC symbol version: GLIBC_' + name)
        versions.add(tuple(map(int, name.split('.'))))
    if not needed or not versions:
        raise ValueError('readelf output lacks NEEDED entries or GLIBC versions')
    return needed, max(versions)


def depends_field(needed, glibc):
    """Derive the Depends field; refuse unknown libraries and symbols above the baseline."""
    if glibc > GLIBC_BASELINE:
        raise ValueError('GLIBC symbol newer than Debian 12 baseline: ' + '.'.join(map(str, glibc)))
    unknown = [library for library in needed if library not in SHARED_LIBRARIES]
    if unknown:
        raise ValueError('undeclared shared library dependency: ' + ', '.join(unknown))
    packages = {SHARED_LIBRARIES[library] for library in needed}
    fields = ['libc6 (>= ' + '.'.join(map(str, glibc)) + ')']
    fields += sorted(packages - {'libc6'})
    return ', '.join(fields + list(RUNTIME_DEPENDS))


def toolchain_comments(readelf_comment_text):
    """Return the compiler identification strings recorded in the ELF .comment section."""
    lines = re.findall(r'^\s*\[\s*[0-9a-f]+\]\s+(.+?)\s*$', readelf_comment_text, re.M)
    if not any(line.startswith('rustc version ') for line in lines):
        raise ValueError('ELF .comment lacks a rustc version')
    return sorted(set(lines))


def render_control(version, depends, installed_kib):
    """Render DEBIAN/control with a fixed field order."""
    fields = [('Package', PACKAGE), ('Version', version), ('Architecture', ARCH),
              ('Maintainer', MAINTAINER), ('Installed-Size', str(installed_kib)),
              ('Depends', depends), ('Section', 'utils'), ('Priority', 'optional'),
              ('Homepage', HOMEPAGE), ('Description', DESCRIPTION)]
    return ''.join(f'{name}: {value}\n' for name, value in fields)


def render_copyright(root):
    """Render a DEP-5 copyright file carrying COPYRIGHT and the complete GPL-3.0 text."""
    owner = (root / 'COPYRIGHT').read_text(encoding='utf-8').splitlines()[0].removeprefix('Copyright (c) ')
    license_lines = (root / 'LICENSE').read_text(encoding='utf-8').rstrip('\n').splitlines()
    body = '\n'.join(' ' + line if line.strip() else ' .' for line in license_lines)
    return ('Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\n'
            f'Upstream-Name: S3Drive\nSource: {HOMEPAGE}\n'
            'Comment: Third-party components keep their own terms; see THIRD-PARTY-NOTICES.md\n'
            ' and the third-party/ notice packet in this directory.\n\n'
            f'Files: *\nCopyright: {owner}\nLicense: GPL-3.0-only\n\n'
            f'License: GPL-3.0-only\n{body}\n')


def place(stage, relative, mode, source=None, text=None):
    """Write one payload file at ``relative`` from a checked source or text, with an explicit mode."""
    destination = stage / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    if text is not None:
        destination.write_text(text, encoding='utf-8')
    else:
        shutil.copyfile(source, destination)
    os.chmod(destination, mode)


def stage_payload(stage, binary, root, metadata):
    """Lay out the installed tree (binary, helper, docs, notices) under ``stage``."""
    place(stage, 'usr/bin/s3drive', 0o755, source=binary)
    helper = package_notices.regular(root / 'scripts/linux-session.py', root)
    place(stage, 'usr/lib/s3drive/linux-session.py', 0o755, source=helper)
    for source, name in DOCS.items():
        place(stage, f'{DOC}/{name}', 0o644, source=package_notices.regular(root / source, root))
    place(stage, f'{DOC}/copyright', 0o644, text=render_copyright(root))
    notices = stage / DOC / 'third-party'
    notices.mkdir(parents=True)
    package_notices.collect_notices(metadata, notices, root)
    for path in notices.rglob('*'):
        if path.is_file():
            os.chmod(path, 0o644)  # copies inherit the umask; installed docs are world-readable


def payload_files(stage):
    """Return sorted payload files (excluding DEBIAN/), refusing symlinks and special files."""
    files = []
    for path in sorted(stage.rglob('*')):
        relative = path.relative_to(stage)
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError('payload contains a symlink or special file: ' + relative.as_posix())
        if relative.parts[0] != 'DEBIAN' and path.is_file():
            files.append(path)
    return files


def payload_record(stage):
    """Return {path: {sha256, bytes, mode}} for every payload file."""
    return {p.relative_to(stage).as_posix(): {'sha256': package_notices.sha(p), 'bytes': p.stat().st_size,
                                              'mode': oct(p.stat().st_mode & 0o7777)}
            for p in payload_files(stage)}


def write_md5sums(stage):
    """Write DEBIAN/md5sums so `dpkg --verify` can check every payload file."""
    lines = [f'{hashlib.md5(p.read_bytes()).hexdigest()}  {p.relative_to(stage).as_posix()}\n'
             for p in payload_files(stage)]
    place(stage, 'DEBIAN/md5sums', 0o644, text=''.join(lines))


def installed_kib(stage):
    """Approximate Installed-Size in KiB, as dpkg-gencontrol does: one block per file or directory."""
    total = 0
    for path in stage.rglob('*'):
        if path.relative_to(stage).parts[0] != 'DEBIAN':
            total += math.ceil(path.stat().st_size / 1024) if path.is_file() else 1
    return total


def normalize_tree(stage, epoch):
    """Make every directory 0755 and every timestamp ``epoch`` so builds do not depend on umask or time."""
    for path in [stage, *stage.rglob('*')]:
        if path.is_dir():
            os.chmod(path, 0o755)
    for path in [stage, *stage.rglob('*')]:
        os.utime(path, (epoch, epoch), follow_symlinks=False)


def build_deb(stage, deb, epoch):
    """Run dpkg-deb with pinned compression, single-threaded xz, root ownership and a fixed epoch."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('DPKG_DEB_')}
    env.update(SOURCE_DATE_EPOCH=str(epoch), LC_ALL='C.UTF-8', TZ='UTC')
    normalize_tree(stage, epoch)
    run('dpkg-deb', '--root-owner-group', '-Zxz', '-z6', '--threads-max=1', '--build', stage, deb, env=env)
    return package_notices.sha(deb)


def assemble(stage, binary, root, metadata, version, depends, manifest):
    """Stage payload, build manifest, md5sums and control; return the payload record."""
    stage_payload(stage, binary, root, metadata)
    manifest = {**manifest, 'files': payload_record(stage)}
    place(stage, f'{DOC}/build-manifest.json', 0o644, text=json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    write_md5sums(stage)
    place(stage, 'DEBIAN/control', 0o644, text=render_control(version, depends, installed_kib(stage)))
    return payload_record(stage)


def check_metadata(metadata, root, source_version):
    """Refuse dependency metadata that does not describe this workspace's CLI."""
    cli = [p for p in metadata['packages'] if p['name'] == 's3drive-cli']
    if (Path(metadata['workspace_root']).resolve() != root.resolve() or len(cli) != 1
            or cli[0]['version'] != source_version or cli[0].get('source') is not None
            or Path(cli[0]['manifest_path']).resolve() != root.resolve() / 'crates/s3drive-cli/Cargo.toml'):
        raise ValueError('dependency metadata does not identify this source workspace')
    if cli[0]['id'] not in {n['id'] for n in metadata['resolve']['nodes']}:
        raise ValueError('CLI missing from resolved dependency graph')


def inspect_binary(binary):
    """Return (Depends field, toolchain strings, max GLIBC) measured from the ELF itself."""
    needed, glibc = elf_requirements(run('readelf', '--wide', '--dynamic', '--version-info', binary))
    comments = toolchain_comments(run('readelf', '--string-dump=.comment', binary))
    return depends_field(needed, glibc), comments, '.'.join(map(str, glibc))


def source_identity(root):
    """Return the commit, tree, commit epoch and Cargo.lock digest of the checkout."""
    return {'source_commit': run('git', 'rev-parse', 'HEAD', cwd=root),
            'source_tree': run('git', 'rev-parse', 'HEAD^{tree}', cwd=root),
            'source_epoch': int(run('git', 'log', '-1', '--format=%ct', cwd=root)),
            'cargo_lock_sha256': package_notices.sha(root / 'Cargo.lock')}


def parse_args(argv=None):
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True, help='release CLI built in Debian 12')
    parser.add_argument('--dependencies', type=Path, required=True,
                        help=f'cargo metadata --locked --format-version 1 --filter-platform {TARGET}')
    parser.add_argument('--output-root', type=Path, required=True, help='new directory outside the checkout')
    parser.add_argument('--test-older-version', help='hosted upgrade fixture only; binary unchanged')
    return parser.parse_args(argv)


def build(args, root=ROOT):
    """Check every input, build the .deb and return the package record."""
    source_version = tomllib.loads((root / 'Cargo.toml').read_text())['workspace']['package']['version']
    version = package_version(source_version, args.test_older_version, os.environ.get('GITHUB_ACTIONS') == 'true')
    output = check_output_path(args.output_root, root)
    check_source(root)
    binary = check_binary(args.binary, source_version)
    metadata = json.loads(args.dependencies.read_text(encoding='utf-8'))
    check_metadata(metadata, root, source_version)
    depends, toolchain, glibc = inspect_binary(binary)
    identity = source_identity(root)
    manifest = {**identity, 'package_version': version, 'binary_version': source_version, 'target': TARGET,
                'test_fixture': bool(args.test_older_version), 'max_glibc': glibc, 'toolchain': toolchain}
    output.mkdir(parents=True)
    files = assemble(output / 'stage', binary, root, metadata, version, depends, manifest)
    deb = output / f'{PACKAGE}_{version}_{ARCH}.deb'
    record = {**manifest, 'deb': deb.name, 'sha256': build_deb(output / 'stage', deb, identity['source_epoch']),
              'depends': depends, 'files': files}
    (output / 'package.json').write_text(json.dumps(record, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return record


def main():
    """Build the package and print a one-line summary for the CI log."""
    record = build(parse_args())
    summary = {k: record[k] for k in ('source_commit', 'deb', 'sha256', 'package_version', 'depends', 'max_glibc')}
    print('PRIVATE_DEB_BUILT ' + json.dumps(summary, sort_keys=True))


if __name__ == '__main__':
    main()
