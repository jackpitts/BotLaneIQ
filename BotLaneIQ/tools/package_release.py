"""Package source and a clean, previously assembled Windows runtime.

Use a trusted output of build_windows_portable.py, not a user's installation.
Generated archives, runtime manifests and hashes belong in build/ or dist/.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
from datetime import datetime, timezone
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from botlane import __version__ as VERSION
from tools.project_files import app_files, source_files, copy_application
from tools.build_windows_portable import audit_runtime, pe_info


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def make_zip(path, entries):
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for source, name in sorted(entries, key=lambda x: x[1]):
            archive.write(source, name)
    with zipfile.ZipFile(path) as archive:
        if bad := archive.testzip():
            raise ValueError('Corrupt archive member: ' + bad)


def runtime_files(root):
    """Reject obvious local files, generated caches and links in a clean bundle."""
    root = Path(root)
    output = []
    for folder in ('runtime', 'licenses'):
        for p in sorted((root/folder).rglob('*')):
            if p.is_symlink():
                raise ValueError('Symlink in runtime bundle.')
            if not p.is_file():
                continue
            if '__pycache__' in p.parts or p.suffix.lower() in ('.pyc', '.pyo', '.pdb'):
                continue
            if (p.suffix.lower() in ('.db', '.sqlite', '.sqlite3', '.jsonl', '.log', '.key', '.pfx', '.p12', '.env')
                    or p.name.casefold() == 'lockfile' or p.name.startswith('.env')
                    or p.name.endswith(('-wal', '-shm', '-journal'))):
                raise ValueError('Unexpected local file in runtime bundle: ' + p.name)
            output.append(p)
    return output


def package(template, out, launcher_dir=None):
    template, out = Path(template).resolve(), Path(out).resolve()
    if not (template/'runtime/python313.dll').is_file() or not (template/'BotLaneIQ.exe').is_file():
        raise ValueError('A verified Windows runtime bundle is required.')
    target = out/'portable'/'BotLaneIQ'
    if target.exists():
        raise ValueError('Choose a new output directory.')
    dependencies = json.loads((template/'DEPENDENCIES.json').read_text(encoding='utf-8'))
    manifest = json.loads((template/'RUNTIME_SHA256.json').read_text(encoding='utf-8'))
    files = runtime_files(template)
    # Check every copied byte against the original builder manifest.
    for p in files:
        rel = p.relative_to(template).as_posix()
        if manifest.get(rel) != digest(p):
            raise ValueError('Missing or invalid runtime hash: '+rel)
    target.mkdir(parents=True)
    for p in files:
        dest = target / p.relative_to(template)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dest)
    original = template/'BotLaneIQ.exe'
    if manifest.get('BotLaneIQ.exe') != digest(original):
        raise ValueError('Original launcher hash mismatch.')
    launcher = original
    if launcher_dir:
        launcher_dir = Path(launcher_dir)
        branding = json.loads((launcher_dir/'BRANDING_BUILD.json').read_text(encoding='utf-8'))
        launcher = launcher_dir/'BotLaneIQ.exe'
        if branding['application_version'] != VERSION or branding['launcher_sha256'] != digest(launcher):
            raise ValueError('Branded launcher version/hash mismatch.')
        if branding['launcher_source_sha256'] != digest(ROOT/'tools/launcher_windows.c'):
            raise ValueError('Branded launcher was not built from current source.')
        dependencies.update(launcher_sha256=branding['launcher_sha256'],
                            launcher_source_sha256=branding['launcher_source_sha256'],
                            compiler_version=branding['compiler_version'],
                            compiler_sha256=branding['compiler_sha256'])
        shutil.copy2(launcher_dir/'BRANDING_BUILD.json', target/'BRANDING_BUILD.json')
    info = pe_info(launcher)
    if not info['x64'] or info['subsystem'] != 2:
        raise ValueError('Expected Windows x64 GUI launcher.')
    shutil.copy2(launcher, target/'BotLaneIQ.exe')
    shutil.copy2(ROOT/'tools/launcher_windows.c', target/'launcher_windows.c')
    copy_application(target)
    dependencies.update(application_version=VERSION,
                        application_integrated_at_utc=datetime.now(timezone.utc).isoformat(),
                        windows_execution_tested=False)
    (target/'DEPENDENCIES.json').write_text(json.dumps(dependencies, indent=2)+'\n', encoding='utf-8')
    audit = audit_runtime(target)
    if audit['unresolved_non_system_imports']:
        raise ValueError('Unresolved runtime imports.')
    (target/'DEPENDENCY_AUDIT.json').write_text(json.dumps(audit, indent=2)+'\n', encoding='utf-8')
    (target/'APPLICATION_SHA256.json').write_text(json.dumps({
        p.relative_to(ROOT).as_posix(): digest(p) for p in app_files()
    }, indent=2)+'\n', encoding='utf-8')
    (target/'RUNTIME_SHA256.json').write_text(json.dumps({
        p.relative_to(target).as_posix(): digest(p) for p in runtime_files(target) + [target/'BotLaneIQ.exe']
    }, indent=2)+'\n', encoding='utf-8')
    source_zip = out/f'BotLaneIQ-v{VERSION}-source.zip'
    full = out/f'BotLaneIQ-v{VERSION}-Windows-x64.zip'
    update = out/f'BotLaneIQ-v{VERSION}-update.zip'
    make_zip(source_zip, [(p, 'BotLaneIQ/'+p.relative_to(ROOT).as_posix()) for p in source_files()])
    make_zip(full, [(p, 'BotLaneIQ/'+p.relative_to(target).as_posix()) for p in target.rglob('*') if p.is_file()])
    update_files = [target/p.relative_to(ROOT) for p in app_files()]
    update_files += [target/n for n in ('BotLaneIQ.exe','DEPENDENCIES.json','DEPENDENCY_AUDIT.json',
                                        'APPLICATION_SHA256.json','RUNTIME_SHA256.json','launcher_windows.c')]
    if launcher_dir:
        update_files.append(target/'BRANDING_BUILD.json')
    make_zip(update, [(p, 'BotLaneIQ/'+p.relative_to(target).as_posix()) for p in update_files])
    report = [{'name': p.name, 'bytes': p.stat().st_size, 'sha256': digest(p)} for p in (source_zip, full, update)]
    (out/'checksums.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime-bundle', type=Path, required=True)
    parser.add_argument('--launcher-dir', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(package(args.runtime_bundle,args.output,args.launcher_dir), indent=2))


if __name__ == '__main__':
    main()
