"""Rebuild only the native Windows launcher with the project's icon resources.

Uses a supplied Zig compiler. No download and no execution of Windows binaries.
The Python/Qt runtime is unchanged. The result can be passed to package_release.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from botlane import __version__
from tools.build_windows_portable import pe_info, dll_imports


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zig', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'\d+\.\d+\.\d+', __version__):
        raise ValueError('Invalid application version')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    compiler = args.zig.resolve()
    icon = ROOT / 'data/brand/app.ico'
    template = ROOT / 'tools/launcher_branding.rc.in'
    source = ROOT / 'tools/launcher_windows.c'
    resource = output / 'launcher_branding.rc'
    # Forward slashes are valid in RC resource paths and avoid backslash escapes.
    icon_path = icon.as_posix().replace('"', '\\"')
    rc = template.read_text().replace('@ICON@', icon_path).replace('@VERSION@', __version__)
    rc = rc.replace('@VERSION_NUM@', __version__.replace('.', ',') + ',0')
    resource.write_text(rc, encoding='utf-8')
    obj = output / 'launcher_branding.obj'
    subprocess.run([str(compiler), 'rc', '/c', '65001', '/fo', str(obj),
                    '/:output-format', 'coff', '/:target', 'X64', '--', str(resource)], check=True)
    binary = output / 'BotLaneIQ.exe'
    subprocess.run([str(compiler), 'cc', '-target', 'x86_64-windows-gnu', '-municode',
                    '-O2', '-Wl,--subsystem,windows', str(source), str(obj),
                    '-o', str(binary), '-luser32'], check=True)
    info = pe_info(binary)
    if not info['x64'] or info['subsystem'] != 2:
        raise ValueError('Invalid launcher target')
    report = {'application_version': __version__, 'launcher_sha256': digest(binary),
              'launcher_source_sha256': digest(source), 'resource_template_sha256': digest(template),
              'icon_sha256': digest(icon), 'compiler_sha256': digest(compiler),
              'compiler_version': subprocess.check_output([str(compiler), 'version'], text=True).strip(),
              'launcher': info, 'imports': dll_imports(binary),
              'windows_execution_tested': False,
              'notice': 'Native launcher rebuilt only to embed icon and version metadata; Python/Qt runtime unchanged.'}
    (output / 'BRANDING_BUILD.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
