"""Third-party notice collection shared by the Windows MSI and Linux .deb builders.

Every function takes the source workspace ``root`` explicitly so callers (and
their tests) decide which tree is read; nothing here consults a module global.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tomllib

NOTICE = re.compile(r'^(licen[cs]e|copying|copyright|notice|authors|patents)(?:$|[._-])', re.I)
MAX_NOTICE_BYTES = 8 * 1024 * 1024
MAX_PACKET_BYTES = 64 * 1024 * 1024


def sha(path):
    """Return the hex SHA-256 of a file's bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def regular(path, root):
    """Return ``path`` if it is a bounded regular file inside ``root`` with no symlink on the way."""
    path = Path(path)
    if ('..' in path.parts or not path.is_relative_to(root)
            or not path.resolve().is_relative_to(root.resolve())
            or any(p.is_symlink() for p in (path, *path.parents))):
        raise ValueError('notice source escapes package or is a symlink')
    if not path.is_file() or path.stat().st_size > MAX_NOTICE_BYTES:
        raise ValueError('missing or oversized notice source')
    return path


def _fallback_record(package, root):
    """Look up the pinned provenance record for a crate that ships no notice files."""
    index = root / 'packaging/notices/provenance.json'
    if not index.exists():
        return None
    records = json.loads(index.read_text(encoding='utf-8'))
    return records.get(package['name'] + '-' + package['version'])


def _check_fallback_identity(package, record, root):
    """Refuse a fallback unless license, locked crate checksum and upstream commit all match."""
    if record['license'] != package.get('license'):
        raise ValueError('fallback license declaration mismatch')
    lock = tomllib.loads((root / 'Cargo.lock').read_text())['package']
    pinned = [p for p in lock if p['name'] == package['name'] and p['version'] == package['version']]
    if len(pinned) != 1 or pinned[0].get('checksum') != record['crate_sha256']:
        raise ValueError('fallback crate identity mismatch')
    vcs = Path(package['manifest_path']).parent / '.cargo_vcs_info.json'
    if json.loads(vcs.read_text(encoding='utf-8'))['git']['sha1'] != record['upstream_commit']:
        raise ValueError('fallback upstream source identity mismatch')


def notice_fallback(package, root):
    """Return (base, paths, record) for a pinned, digest-checked fallback notice set, or None."""
    record = _fallback_record(package, root)
    if record is None:
        return None
    _check_fallback_identity(package, record, root)
    base = root / 'packaging/notices' / (package['name'] + '-' + package['version'])
    paths = []
    for file in record['files']:
        path = regular(base / file['name'], base)
        if sha(path) != file['sha256']:
            raise ValueError('fallback notice content mismatch')
        paths.append(path)
    return base, paths, record


def _resolved_packages(metadata):
    """Return metadata packages restricted to the resolved graph when one is present."""
    resolved = {node['id'] for node in metadata['resolve']['nodes']} if metadata.get('resolve') else None
    if resolved is not None and not resolved:
        raise ValueError('empty resolved dependency graph')
    packages = [p for p in metadata['packages'] if resolved is None or p['id'] in resolved]
    return sorted(packages, key=lambda p: (p['name'], p['version'], p['id']))


def _declared_sources(package, root):
    """Return (base, notice paths) declared by a workspace or registry package."""
    package_root = Path(package['manifest_path']).parent
    source = package.get('source')
    if source is None:
        if not package_root.resolve().is_relative_to(root):
            raise ValueError('unrecognized local dependency')
        return root, [root / 'LICENSE', root / 'COPYRIGHT']
    if not source.startswith('registry+'):
        raise ValueError('unreviewed non-registry dependency')
    paths = [p for p in package_root.rglob('*') if NOTICE.match(p.name) and p.is_file()]
    if package.get('license_file'):
        paths.append(package_root / package['license_file'])
    return package_root, paths


def _notice_sources(package, root):
    """Return (base, paths, provenance) for one package, using a pinned fallback if it has none."""
    name, version = package['name'], package['version']
    if not re.fullmatch(r'[A-Za-z0-9_.+-]+', name + version):
        raise ValueError('unsafe dependency name/version')
    base, paths = _declared_sources(package, root)
    if not package.get('license') and not package.get('license_file'):
        raise ValueError(f'missing license declaration: {name} {version}')
    if paths:
        return base, paths, None
    fallback = notice_fallback(package, root)
    if fallback is None:
        raise ValueError(f'missing license/notice files: {name} {version}')
    return fallback


def _copy_notice(path, base, output, prefix):
    """Copy one checked notice under ``output/prefix`` and return its packet record."""
    regular(path, base)
    destination = output / prefix / path.relative_to(base)
    if (not destination.resolve().is_relative_to(output.resolve())
            or any(p.is_symlink() for p in (destination, *destination.parents))):
        raise ValueError('notice destination escapes packet')
    if destination.exists():
        raise ValueError('duplicate dependency notice destination')
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, destination)
    return {'path': destination.relative_to(output).as_posix(), 'sha256': sha(destination)}


def collect_notices(metadata, output, root):
    """Copy every resolved dependency's notices into ``output`` and write inventory.json."""
    inventory = []
    total = 0
    for package in _resolved_packages(metadata):
        base, paths, provenance = _notice_sources(package, root)
        records = []
        for path in sorted(set(paths)):
            total += regular(path, base).stat().st_size
            if total > MAX_PACKET_BYTES:
                raise ValueError('notice packet size limit')
            records.append(_copy_notice(path, base, output, package['name'] + '-' + package['version']))
        inventory.append({'name': package['name'], 'version': package['version'], 'source': package.get('source'),
                          'license': package.get('license'), 'notices': records, 'fallback_provenance': provenance})
    (output / 'inventory.json').write_text(json.dumps(inventory, indent=2) + '\n', encoding='utf-8')
    return inventory
