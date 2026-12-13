#!/usr/bin/env python3
"""Assemble an auditable Windows x64 portable runtime on any build host.

Downloads are pinned and SHA-256 verified. No executable downloaded for Windows
is run on the build host. The generated package still needs a Windows smoke test.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import platform
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
PYTHON_VERSION = "3.13.17"
QT_VERSION = "6.8.3"
DEPENDENCIES = [
    {
        "name": "Python embedded x64", "version": PYTHON_VERSION,
        "file": "python-3.13.17-embed-amd64.zip",
        "url": "https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip",
        "sha256": "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38",
        "reference": "https://www.python.org/downloads/release/python-31317/",
        "license": "PSF and bundled notices, runtime/LICENSE.txt",
    },
    {
        "name": "PySide6-Essentials", "version": QT_VERSION,
        "file": "PySide6_Essentials-6.8.3-cp39-abi3-win_amd64.whl",
        "url": "https://files.pythonhosted.org/packages/8e/0f/5d8c6da7586e57ee032643e0c0e62335ef1a1add1a980160ddd1654f1d8d/PySide6_Essentials-6.8.3-cp39-abi3-win_amd64.whl",
        "sha256": "3c0fae5550aff69f2166f46476c36e0ef56ce73d84829eac4559770b0c034b07",
        "reference": "https://pypi.org/pypi/PySide6-Essentials/6.8.3/json",
        "license": "LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only; original wheel metadata retained",
    },
    {
        "name": "shiboken6", "version": QT_VERSION,
        "file": "shiboken6-6.8.3-cp39-abi3-win_amd64.whl",
        "url": "https://files.pythonhosted.org/packages/aa/29/e77f3fba5337f2d98f977eece0fd24cda6cf7d83be2699514d2ca1d34f6c/shiboken6-6.8.3-cp39-abi3-win_amd64.whl",
        "sha256": "bca3a94513ce9242f7d4bbdca902072a1631888e0aa3a8711a52cc5dbe93588f",
        "reference": "https://pypi.org/pypi/shiboken6/6.8.3/json",
        "license": "LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only; original wheel metadata retained",
    },
]
LICENSES = [
    ("LGPL-3.0-only.txt", "da7eabb7bafdf7d3ae5e9f223aa5bdc1eece45ac569dc21b3b037520b4464768"),
    ("GPL-3.0-only.txt", "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903"),
    ("Qt-GPL-exception-1.0.txt", "40678d338ce53cd93f8b22b281a2ecbcaa3ee65ce60b25ffb0c462b0530846b2"),
]
LICENSE_BASE = "https://raw.githubusercontent.com/pyside/pyside-setup/v6.8.3/LICENSES/"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def obtain(url: str, expected_hash: str, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        temporary = destination.with_suffix(destination.suffix + ".part")
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "BotLaneIQ-build/0.2"})
            with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as stream:
                if not response.url.startswith("https://"):
                    raise ValueError("Il download ha perso HTTPS.")
                shutil.copyfileobj(response, stream)
            if sha256(temporary) != expected_hash:
                raise ValueError("Hash SHA-256 non corrispondente: " + destination.name)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    if sha256(destination) != expected_hash:
        raise ValueError("File in cache con hash diverso: " + destination.name)
    return destination


def extract_checked(archive: Path, destination: Path) -> None:
    root = destination.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as source:
        for member in source.infolist():
            rel = PurePosixPath(member.filename)
            if rel.is_absolute() or ".." in rel.parts or "\\" in member.filename or any(":" in p for p in rel.parts):
                raise ValueError("Percorso non sicuro nell'archivio: " + member.filename)
            target = root.joinpath(*rel.parts)
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if (member.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Collegamento simbolico non previsto nell'archivio.")
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open(member) as inp, target.open("wb") as out:
                shutil.copyfileobj(inp, out)


def pe_info(path: Path) -> dict:
    data = path.read_bytes()
    if data[:2] != b"MZ" or len(data) < 64:
        raise ValueError("File non PE: " + path.name)
    offset = struct.unpack_from("<I", data, 0x3c)[0]
    if data[offset:offset+4] != b"PE\0\0":
        raise ValueError("Firma PE non valida: " + path.name)
    machine = struct.unpack_from("<H", data, offset+4)[0]
    magic = struct.unpack_from("<H", data, offset+24)[0]
    subsystem = struct.unpack_from("<H", data, offset+24+68)[0]
    return {"machine": hex(machine), "optional_magic": hex(magic),
            "subsystem": subsystem, "x64": machine == 0x8664 and magic == 0x20b}



def dll_imports(path: Path) -> list[str]:
    """Read direct and delay imports without loading a Windows binary."""
    data = path.read_bytes()
    pe_info(path)
    pe = struct.unpack_from("<I", data, 0x3c)[0]
    sections_n = struct.unpack_from("<H", data, pe+6)[0]
    optional_size = struct.unpack_from("<H", data, pe+20)[0]
    optional = pe+24
    section_table = optional+optional_size
    sections = []
    for i in range(sections_n):
        entry = section_table+i*40
        virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from("<IIII", data, entry+8)
        sections.append((virtual_address, max(virtual_size, raw_size), raw_pointer))
    def offset(rva: int) -> int:
        for start, size, raw in sections:
            if start <= rva < start+size:
                point = raw+rva-start
                if point >= len(data):
                    raise ValueError("RVA PE fuori dal file.")
                return point
        raise ValueError("RVA PE non mappabile.")
    def name(rva: int) -> str:
        start = offset(rva)
        end = data.find(b"\0", start, start+1024)
        if end == -1:
            raise ValueError("Nome import PE non terminato.")
        return data[start:end].decode("ascii")
    directories = optional+112
    dependencies = []
    import_rva = struct.unpack_from("<I", data, directories+8)[0]
    if import_rva:
        cursor = offset(import_rva)
        for _ in range(4096):
            descriptor = struct.unpack_from("<IIIII", data, cursor)
            if not any(descriptor):
                break
            dependencies.append(name(descriptor[3]))
            cursor += 20
        else:
            raise ValueError("Tabella import PE troppo lunga.")
    delay_rva = struct.unpack_from("<I", data, directories+13*8)[0]
    image_base = struct.unpack_from("<Q", data, optional+24)[0]
    if delay_rva:
        cursor = offset(delay_rva)
        for _ in range(4096):
            descriptor = struct.unpack_from("<IIIIIIII", data, cursor)
            if not any(descriptor):
                break
            name_rva = descriptor[1] if descriptor[0]&1 else descriptor[1]-image_base
            dependencies.append(name(name_rva))
            cursor += 32
        else:
            raise ValueError("Tabella delay import PE troppo lunga.")
    return sorted(set(dependencies), key=str.casefold)


SYSTEM_DLLS = set("""
advapi32.dll authz.dll avrt.dll bcrypt.dll bcryptprimitives.dll cabinet.dll cfgmgr32.dll
combase.dll comctl32.dll comdlg32.dll crypt32.dll cryptbase.dll d3d9.dll d3d11.dll
d3d12.dll d3dcompiler_47.dll dcomp.dll dhcpcsvc.dll dnsapi.dll dwmapi.dll dwrite.dll
dxcore.dll dxgi.dll gdi32.dll imm32.dll iphlpapi.dll kernel32.dll kernelbase.dll
mpr.dll msvcrt.dll ncrypt.dll netapi32.dll normaliz.dll ntdll.dll ole32.dll
oleaut32.dll opengl32.dll pdh.dll powrprof.dll propsys.dll psapi.dll rpcrt4.dll
secur32.dll setupapi.dll shell32.dll shcore.dll shlwapi.dll user32.dll userenv.dll
usp10.dll uxtheme.dll version.dll winhttp.dll wininet.dll winmm.dll winspool.drv
wintrust.dll wldap32.dll ws2_32.dll wtsapi32.dll uiautomationcore.dll
""".split())


def audit_runtime(output: Path) -> dict:
    paths = [p for p in output.rglob("*") if p.is_file() and p.suffix.lower() in (".dll", ".pyd", ".exe")]
    by_name = {}
    for path in sorted(paths, key=lambda p: len(p.parts)):
        by_name.setdefault(path.name.casefold(), path)
    site = output/"runtime"/"Lib"/"site-packages"
    roots = [output/"BotLaneIQ.exe", output/"runtime"/"pythonw.exe"]
    roots += list((output/"runtime").glob("*.pyd"))
    roots += [site/"PySide6"/(module+".pyd") for module in ("QtCore", "QtGui", "QtWidgets")]
    roots += [site/"shiboken6"/"Shiboken.pyd", site/"PySide6"/"plugins"/"platforms"/"qwindows.dll"]
    styles = site/"PySide6"/"plugins"/"styles"
    if styles.exists():
        roots.extend(styles.glob("*.dll"))
    queue = list(roots)
    reviewed = {}
    missing = {}
    systems = set()
    while queue:
        path = queue.pop()
        rel = str(path.relative_to(output)).replace("\\","/")
        if rel in reviewed:
            continue
        if not path.is_file() or not pe_info(path)["x64"]:
            raise ValueError("Modulo x64 assente o non valido: "+rel)
        names = dll_imports(path)
        reviewed[rel] = names
        for dependency in names:
            key = dependency.casefold()
            if key in by_name:
                queue.append(by_name[key])
            elif key in SYSTEM_DLLS or key.startswith(("api-ms-win-", "ext-ms-win-")):
                systems.add(dependency)
            else:
                missing.setdefault(dependency, []).append(rel)
    return {
        "type": "PE import closure (direct and delayed imports)",
        "root_modules": [str(p.relative_to(output)).replace("\\","/") for p in roots],
        "reviewed_modules": reviewed,
        "windows_system_imports": sorted(systems),
        "unresolved_non_system_imports": missing,
        "limitations": "Non esegue il codice; driver, caricamenti dinamici e compatibilità Windows richiedono prova reale.",
    }


def find_zig(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit).expanduser().resolve()
        if path.is_file():
            return path
        raise ValueError("Compilatore Zig non trovato.")
    system = shutil.which("zig")
    if system:
        return Path(system)
    spec = importlib.util.find_spec("ziglang")
    if spec and spec.origin:
        candidate = Path(spec.origin).parent / ("zig.exe" if sys.platform == "win32" else "zig")
        if candidate.is_file():
            return candidate
    raise ValueError("Installa ziglang o indica --zig; il build non esegue installazioni automatiche.")


def assemble(output: Path, cache: Path, zig: Path, include_app: bool = False) -> dict:
    output = output.expanduser().resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("La cartella di destinazione deve essere nuova o vuota.")
    output.mkdir(parents=True, exist_ok=True)
    runtime = output / "runtime"
    site = runtime / "Lib" / "site-packages"
    records = []
    for dependency in DEPENDENCIES:
        downloaded = obtain(dependency["url"], dependency["sha256"], cache/dependency["file"])
        extract_checked(downloaded, runtime if dependency["file"].endswith(".zip") else site)
        records.append({**dependency, "bytes": downloaded.stat().st_size})
    (runtime/"python313._pth").write_text(
        "python313.zip\n.\n..\nLib/site-packages\nimport site\n", encoding="utf-8"
    )
    # PySide's own bootstrap adds its DLL directories. Keep that implementation
    # and all wheel metadata/plugin paths unchanged.
    license_dir = output / "licenses"
    license_dir.mkdir()
    shutil.copy2(runtime/"LICENSE.txt", license_dir/"Python-LICENSE.txt")
    license_records = []
    for filename, digest in LICENSES:
        item = obtain(LICENSE_BASE+filename, digest, cache/filename)
        shutil.copy2(item, license_dir/filename)
        license_records.append({"file": filename, "url": LICENSE_BASE+filename, "sha256": digest})
    # The native launcher uses the compiler's MinGW startup/runtime objects.
    # Preserve their notices alongside the interpreted-runtime licenses.
    for relative, filename in (("LICENSE", "Zig-LICENSE.txt"),
                               ("lib/libc/mingw/COPYING", "MinGW-W64-COPYING.txt")):
        item = zig.parent/relative
        if not item.is_file():
            raise ValueError("Avviso del compilatore mancante: "+str(item))
        shutil.copy2(item, license_dir/filename)
        license_records.append({"file": filename, "source": "Zig compiler distribution",
                                "sha256": sha256(item)})
    (license_dir/"THIRD_PARTY_NOTICES.md").write_text(
        "# Dipendenze della distribuzione portatile\n\n"
        "Python 3.13.17: PSF License e avvisi inclusi in Python-LICENSE.txt.\n\n"
        "PySide6 Essentials e Shiboken 6.8.3: moduli caricati dinamicamente; "
        "i metadati e gli avvisi originali dei wheel sono conservati nel runtime. "
        "Sono inclusi i testi LGPLv3, GPLv3 e dell'eccezione Qt. "
        "Nessuna libreria Qt o Python è stata modificata; il solo file di "
        "configurazione python313._pth è predisposto per il percorso locale.\n\n"
        "Sorgenti corrispondenti:\n\n"
        "- Python: https://www.python.org/downloads/release/python-31317/\n"
        "- PySide/Shiboken: https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.8.3\n"
        "- Qt 6.8.3: https://download.qt.io/archive/qt/6.8/6.8.3/single/\n\n"
        "Le DLL restano sostituibili; il programma non limita la modifica delle "
        "dipendenze o il debugging consentito dalle rispettive licenze. "
        "I file MSVC inclusi provengono dai pacchetti originali Python/Qt.\n",
        encoding="utf-8",
    )
    launcher_source = PROJECT/"tools"/"launcher_windows.c"
    command = [str(zig), "cc", "-target", "x86_64-windows-gnu", "-municode",
               "-O2", "-Wl,--subsystem,windows", str(launcher_source),
               "-o", str(output/"BotLaneIQ.exe"), "-luser32"]
    subprocess.run(command, check=True)
    launcher = pe_info(output/"BotLaneIQ.exe")
    if not launcher["x64"] or launcher["subsystem"] != 2:
        raise ValueError("Il launcher non è un eseguibile GUI Windows x64.")
    shutil.copy2(launcher_source, output/"launcher_windows.c")
    (output/"AVVIA_DIAGNOSTICA.cmd").write_text(
        '@echo off\r\nsetlocal\r\ncd /d "%~dp0"\r\n'
        '"%~dp0runtime\\python.exe" -I -B "%~dp0desktop.py"\r\n'
        'echo.\r\npause\r\n', encoding="utf-8", newline=""
    )
    if include_app:
        sys.path.insert(0, str(PROJECT))
        from tools.project_files import copy_application
        copy_application(output, PROJECT)
    required = [
        runtime/"pythonw.exe", runtime/"python313.dll",
        site/"PySide6"/"QtWidgets.pyd", site/"PySide6"/"QtCore.pyd",
        site/"PySide6"/"QtGui.pyd", site/"PySide6"/"plugins"/"platforms"/"qwindows.dll",
        site/"shiboken6"/"Shiboken.pyd",
    ]
    for path in required:
        if not path.is_file() or not pe_info(path)["x64"]:
            raise ValueError("Componente Windows x64 mancante o non valido: "+str(path))
    audit = audit_runtime(output)
    (output/"DEPENDENCY_AUDIT.json").write_text(json.dumps(audit, indent=2)+"\n", encoding="utf-8")
    if audit["unresolved_non_system_imports"]:
        raise ValueError("Dipendenze non di sistema mancanti: "+repr(audit["unresolved_non_system_imports"]))
    report = {
        "format": "botlane-iq-windows-portable-build", "schema_version": 1,
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "host_platform": platform.platform(), "target": "Windows x64",
        "python": PYTHON_VERSION, "qt": QT_VERSION,
        "dependencies": records, "licenses": license_records,
        "launcher_source_sha256": sha256(launcher_source),
        "launcher": launcher, "launcher_sha256": sha256(output/"BotLaneIQ.exe"),
        "compiler_version": subprocess.check_output([str(zig), "version"], text=True).strip(),
        "compiler_sha256": sha256(zig),
        "windows_execution_tested": False, "application_copied": include_app,
        "notice": "Preparato e controllato staticamente. Richiede prova reale su Windows.",
    }
    (output/"DEPENDENCIES.json").write_text(json.dumps(report, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    hashes = {str(path.relative_to(output)).replace("\\","/"): sha256(path)
              for path in sorted(output.rglob("*")) if path.is_file()}
    (output/"RUNTIME_SHA256.json").write_text(json.dumps(hashes, indent=2)+"\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=PROJECT/"build"/"cache")
    parser.add_argument("--zig", help="Percorso del compilatore Zig")
    parser.add_argument("--include-app", action="store_true", help="Copia anche il codice applicativo corrente")
    options = parser.parse_args()
    report = assemble(options.output, options.cache, find_zig(options.zig), options.include_app)
    print(json.dumps({"output": str(options.output.resolve()), "python": report["python"],
                      "qt": report["qt"], "windows_execution_tested": False}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

