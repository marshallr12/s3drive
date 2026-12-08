#!/usr/bin/env python3
"""Portable Linux .deb recipe tests (phase L1), not install-lifecycle or mount acceptance.

The reproducibility test builds a stub payload with the local dpkg-deb; the
real Debian 12 ELF path is proven only by the hosted linux-package job.
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('linux_package', Path(__file__).with_name('build-linux-package.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

# Trimmed `readelf --wide --dynamic --version-info` output of a Debian 12 build.
READELF = '''
Dynamic section at offset 0x1 contains 30 entries:
  Tag        Type                         Name/Value
 0x0000000000000001 (NEEDED)             Shared library: [libgcc_s.so.1]
 0x0000000000000001 (NEEDED)             Shared library: [libm.so.6]
 0x0000000000000001 (NEEDED)             Shared library: [libc.so.6]
 0x0000000000000001 (NEEDED)             Shared library: [ld-linux-x86-64.so.2]
Version symbols section '.gnu.version' contains 3 entries:
  000:   0 (*local*)       2 (GLIBC_2.2.5)   3 (GLIBC_2.4)     4 (GCC_3.0)
Version needs section '.gnu.version_r' contains 2 entries:
  0x0000: Version: 1  File: libgcc_s.so.1  Cnt: 1
  0x0010:   Name: GCC_3.0  Flags: none  Version: 4
  0x0020: Version: 1  File: libc.so.6  Cnt: 3
  0x0030:   Name: GLIBC_2.34  Flags: none  Version: 5
  0x0040:   Name: GLIBC_2.4  Flags: none  Version: 3
  0x0050:   Name: GLIBC_2.2.5  Flags: none  Version: 2
'''
COMMENT = '''
String dump of section '.comment':
  [     0]  rustc version 1.99.1 (58cf8f9c3 2026-10-13)
  [    2c]  GCC: (Debian 12.2.0-14+deb12u1) 12.2.0
'''
EXPECTED_PAYLOAD = {
    'usr/bin/s3drive': 0o755,
    'usr/lib/s3drive/linux-session.py': 0o755,
    'usr/share/doc/s3drive/README.md': 0o644,
    'usr/share/doc/s3drive/THIRD-PARTY-NOTICES.md': 0o644,
    'usr/share/doc/s3drive/build-manifest.json': 0o644,
    'usr/share/doc/s3drive/config.example.toml': 0o644,
    'usr/share/doc/s3drive/copyright': 0o644,
    'usr/share/doc/s3drive/linux-mount.md': 0o644,
    'usr/share/doc/s3drive/managed-bootstrap.md': 0o644,
    'usr/share/doc/s3drive/startup-and-sessions.md': 0o644,
    'usr/share/doc/s3drive/third-party/inventory.json': 0o644,
    'usr/share/doc/s3drive/third-party/s3drive-cli-0.1.0/COPYRIGHT': 0o644,
    'usr/share/doc/s3drive/third-party/s3drive-cli-0.1.0/LICENSE': 0o644,
}


def workspace_metadata(root):
    """Minimal resolved metadata: the workspace CLI only, so notices come from ``root``."""
    cli = {'name': 's3drive-cli', 'version': '0.1.0', 'id': 'cli', 'source': None, 'license': 'GPL-3.0-only',
           'manifest_path': str(root / 'crates/s3drive-cli/Cargo.toml')}
    return {'workspace_root': str(root), 'packages': [cli], 'resolve': {'nodes': [{'id': 'cli'}]}}


def stub_binary(directory, version='0.1.0'):
    """An executable stand-in that reports a CLI version like the real binary."""
    path = directory / 's3drive'
    path.write_text(f'#!/bin/sh\necho "s3drive-cli {version}"\n')
    path.chmod(0o755)
    return path


def copy_sources(root):
    """Copy only the files the payload reads into a scratch workspace root."""
    for name in [*m.DOCS, 'LICENSE', 'COPYRIGHT', 'scripts/linux-session.py']:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(m.ROOT / name, root / name)
    (root / 'crates/s3drive-cli').mkdir(parents=True)


def assemble_stub(directory, root=m.ROOT):
    """Stage a complete stub package under ``directory`` and return the stage path."""
    stage = directory / 'stage'
    manifest = {'source_commit': '0' * 40, 'test_fixture': True}
    depends = m.depends_field(*m.elf_requirements(READELF))
    m.assemble(stage, stub_binary(directory), root, workspace_metadata(root), '0.1.0-1', depends, manifest)
    return stage


class VersionAndSourceTests(unittest.TestCase):
    def test_package_version_and_hosted_older_fixture(self):
        self.assertEqual(m.package_version('0.1.0'), '0.1.0-1')
        self.assertEqual(m.package_version('0.1.0', '0.0.9', hosted=True), '0.0.9-1')
        for older, hosted in (('0.0.9', False), ('0.1.0', True), ('0.2.0', True), ('0.0.9-1', True)):
            with self.subTest(older=older, hosted=hosted), self.assertRaises(ValueError):
                m.package_version('0.1.0', older, hosted)
        for bad in ('1.2', '1.2.3.4', '1.2.3-beta', '../a', ''):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                m.package_version(bad)

    def test_dirty_tracked_checkout_refused_untracked_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            git = ['git', '-C', d, '-c', 'user.name=t', '-c', 'user.email=t@invalid']
            subprocess.run(git + ['init', '-q'], check=True)
            (root / 'tracked').write_text('one')
            subprocess.run(git + ['add', 'tracked'], check=True)
            subprocess.run(git + ['commit', '-qm', 'fixture'], check=True)
            m.check_source(root)
            (root / 'untracked').write_text('ignored')
            m.check_source(root)
            (root / 'tracked').write_text('two')
            with self.assertRaisesRegex(ValueError, 'clean tracked source'):
                m.check_source(root)

    def test_output_inside_checkout_or_existing_refused(self):
        with self.assertRaisesRegex(ValueError, 'outside checkout'):
            m.check_output_path(m.ROOT / 'target' / 'deb', m.ROOT)
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, 'already exists'):
                m.check_output_path(Path(d), m.ROOT)
            self.assertEqual(m.check_output_path(Path(d) / 'new', m.ROOT), (Path(d) / 'new').resolve())

    def test_binary_version_symlink_and_type_refused(self):
        with tempfile.TemporaryDirectory() as d:
            directory = Path(d)
            binary = stub_binary(directory)
            self.assertEqual(m.check_binary(binary, '0.1.0'), binary)
            with self.assertRaisesRegex(ValueError, 'unexpected binary version'):
                m.check_binary(binary, '0.2.0')
            link = directory / 'link'
            link.symlink_to(binary)
            with self.assertRaisesRegex(ValueError, 'regular file'):
                m.check_binary(link, '0.1.0')
            with self.assertRaisesRegex(ValueError, 'regular file'):
                m.check_binary(directory, '0.1.0')

    def test_metadata_must_describe_this_workspace(self):
        metadata = workspace_metadata(m.ROOT)
        m.check_metadata(metadata, m.ROOT, '0.1.0')
        with self.assertRaisesRegex(ValueError, 'does not identify'):
            m.check_metadata(metadata, m.ROOT, '0.2.0')
        with self.assertRaisesRegex(ValueError, 'does not identify'):
            m.check_metadata({**metadata, 'workspace_root': '/elsewhere'}, m.ROOT, '0.1.0')
        with self.assertRaisesRegex(ValueError, 'resolved dependency graph'):
            m.check_metadata({**metadata, 'resolve': {'nodes': []}}, m.ROOT, '0.1.0')


class ElfAndControlTests(unittest.TestCase):
    def test_symbol_floor_uses_numeric_order_and_known_libraries(self):
        needed, glibc = m.elf_requirements(READELF)
        self.assertEqual(needed, ['ld-linux-x86-64.so.2', 'libc.so.6', 'libgcc_s.so.1', 'libm.so.6'])
        self.assertEqual(glibc, (2, 34))  # 2.34 > 2.4 numerically, not lexically
        self.assertEqual(m.depends_field(needed, glibc),
                         'libc6 (>= 2.34), libgcc-s1, ca-certificates, fuse3, python3 (>= 3.9)')
        self.assertEqual(m.depends_field(['libc.so.6'], (2, 36)), 'libc6 (>= 2.36), ca-certificates, fuse3, python3 (>= 3.9)')

    def test_symbol_newer_than_baseline_refused(self):
        newer = READELF.replace('Name: GLIBC_2.34', 'Name: GLIBC_2.38')
        with self.assertRaisesRegex(ValueError, 'newer than Debian 12 baseline: 2.38'):
            m.depends_field(*m.elf_requirements(newer))
        with self.assertRaisesRegex(ValueError, 'baseline: 2.36.1'):
            m.depends_field(['libc.so.6'], (2, 36, 1))

    def test_private_symbol_unknown_library_and_empty_output_refused(self):
        with self.assertRaisesRegex(ValueError, 'GLIBC_PRIVATE'):
            m.elf_requirements(READELF + '  0x0060:   Name: GLIBC_PRIVATE  Flags: none\n')
        with self.assertRaisesRegex(ValueError, 'libssl.so.3'):
            m.depends_field(['libc.so.6', 'libssl.so.3'], (2, 34))
        with self.assertRaisesRegex(ValueError, 'lacks NEEDED'):
            m.elf_requirements('Dynamic section\n  Name: GLIBC_2.34\n')
        with self.assertRaisesRegex(ValueError, 'lacks NEEDED'):
            m.elf_requirements(' 0x1 (NEEDED)             Shared library: [libc.so.6]\n')

    def test_toolchain_comment_requires_rustc(self):
        self.assertEqual(m.toolchain_comments(COMMENT),
                         ['GCC: (Debian 12.2.0-14+deb12u1) 12.2.0', 'rustc version 1.99.1 (58cf8f9c3 2026-10-13)'])
        with self.assertRaisesRegex(ValueError, 'rustc version'):
            m.toolchain_comments(COMMENT.replace('rustc', 'other'))

    def test_control_rendering_is_exact(self):
        control = m.render_control('0.1.0-1', 'libc6 (>= 2.34), fuse3', 42)
        lines = control.splitlines()
        self.assertEqual(lines[:9], [
            'Package: s3drive', 'Version: 0.1.0-1', 'Architecture: amd64',
            'Maintainer: Marshall Rosenstein <10648043+marshallr12@users.noreply.github.com>',
            'Installed-Size: 42', 'Depends: libc6 (>= 2.34), fuse3', 'Section: utils', 'Priority: optional',
            'Homepage: https://github.com/marshallr12/s3drive'])
        self.assertTrue(lines[9].startswith('Description: '))
        self.assertTrue(all(line.startswith(' ') and line.strip() for line in lines[10:]))
        self.assertTrue(control.endswith('\n') and '\n\n' not in control)

    def test_copyright_is_dep5_with_complete_gpl(self):
        text = m.render_copyright(m.ROOT)
        paragraphs = text.rstrip('\n').split('\n\n')
        self.assertEqual(len(paragraphs), 3)
        self.assertTrue(paragraphs[0].startswith('Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/'))
        self.assertIn('Files: *\nCopyright: 2026 Marshall Rosenstein\nLicense: GPL-3.0-only', paragraphs[1])
        license_lines = paragraphs[2].splitlines()
        self.assertEqual(license_lines[0], 'License: GPL-3.0-only')
        self.assertTrue(all(line.startswith(' ') for line in license_lines[1:]))
        self.assertIn(' Version 3, 29 June 2007', paragraphs[2])
        self.assertIn(' END OF TERMS AND CONDITIONS', paragraphs[2])


class PayloadTests(unittest.TestCase):
    def test_exact_payload_list_modes_and_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            stage = assemble_stub(Path(d))
            files = {p.relative_to(stage).as_posix(): p.stat().st_mode & 0o7777 for p in m.payload_files(stage)}
            self.assertEqual(files, EXPECTED_PAYLOAD)
            self.assertEqual(sorted(p.name for p in (stage / 'DEBIAN').iterdir()), ['control', 'md5sums'])
            manifest = json.loads((stage / m.DOC / 'build-manifest.json').read_text())
            self.assertEqual(set(manifest['files']), set(EXPECTED_PAYLOAD) - {m.DOC + '/build-manifest.json'})
            md5 = (stage / 'DEBIAN/md5sums').read_text().splitlines()
            self.assertEqual(sorted(line.split('  ', 1)[1] for line in md5), sorted(EXPECTED_PAYLOAD))

    def test_symlinked_or_oversized_source_refused(self):
        for case in ('symlink', 'oversize'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as d:
                root = Path(d) / 'root'
                copy_sources(root)
                readme = root / 'README.md'
                if case == 'symlink':
                    readme.unlink()
                    readme.symlink_to(root / 'LICENSE')
                else:
                    with readme.open('r+b') as file:
                        file.truncate(m.package_notices.MAX_NOTICE_BYTES + 1)
                with self.assertRaisesRegex(ValueError, 'symlink' if case == 'symlink' else 'oversized'):
                    assemble_stub(Path(d), root)

    def test_payload_symlink_refused(self):
        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            (stage / 'usr/bin').mkdir(parents=True)
            (stage / 'usr/bin/s3drive').symlink_to('/bin/sh')
            with self.assertRaisesRegex(ValueError, 'symlink or special file'):
                m.payload_files(stage)


@unittest.skipUnless(shutil.which('dpkg-deb'), 'dpkg-deb unavailable')
class DebTests(unittest.TestCase):
    EPOCH = 1_790_000_000

    def build_once(self, directory, umask):
        """Stage and build one stub .deb under a given umask; return its bytes."""
        previous = os.umask(umask)
        try:
            stage = assemble_stub(directory)
        finally:
            os.umask(previous)
        deb = directory / 'out.deb'
        m.build_deb(stage, deb, self.EPOCH)
        return deb

    def test_two_builds_of_one_input_are_byte_identical(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            first = self.build_once(Path(a), 0o022)
            second = self.build_once(Path(b), 0o077)
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_archive_members_owners_modes_and_no_maintainer_scripts(self):
        with tempfile.TemporaryDirectory() as d:
            deb = self.build_once(Path(d), 0o022)
            members = subprocess.run(['ar', 't', deb], check=True, capture_output=True, text=True).stdout.split()
            self.assertEqual(members, ['debian-binary', 'control.tar.xz', 'data.tar.xz'])
            listing = subprocess.run(['dpkg-deb', '--contents', deb], check=True, capture_output=True, text=True).stdout
            entries = [line.split() for line in listing.splitlines()]
            self.assertTrue(all(e[1] == 'root/root' for e in entries))
            files = {e[5].removeprefix('./'): e[0] for e in entries if e[0].startswith('-')}
            self.assertEqual(files, {p: '-rwxr-xr-x' if mode == 0o755 else '-rw-r--r--' for p, mode in EXPECTED_PAYLOAD.items()})
            self.assertTrue(all(e[0] == 'drwxr-xr-x' for e in entries if e[0].startswith('d')))
            self.assertFalse([p for p in files if p.startswith(('etc/', 'lib/systemd', 'usr/lib/systemd'))])
            control = subprocess.run(['dpkg-deb', '--ctrl-tarfile', deb], check=True, capture_output=True).stdout
            names = subprocess.run(['tar', '-t'], input=control, check=True, capture_output=True).stdout.decode().split()
            self.assertEqual(sorted(names), ['./', './control', './md5sums'])
            depends = subprocess.run(['dpkg-deb', '--field', deb, 'Depends'], check=True, capture_output=True, text=True)
            self.assertEqual(depends.stdout.strip(), 'libc6 (>= 2.34), libgcc-s1, ca-certificates, fuse3, python3 (>= 3.9)')


if __name__ == '__main__':
    unittest.main()
