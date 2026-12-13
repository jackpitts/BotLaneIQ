from __future__ import annotations

import hashlib
import os
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

from tools.build_windows_portable import (
    DEPENDENCIES, LICENSES, extract_checked, obtain, pe_info, audit_runtime,
)

PACKAGE = Path(os.environ.get("BOTLANE_WINDOWS_PACKAGE", str(Path(__file__).resolve().parents[1] / "build" / "runtime")))


class WindowsBuildUnitTests(unittest.TestCase):
    def test_dependency_hashes_are_pinned(self):
        for item in DEPENDENCIES:
            self.assertEqual(len(item["sha256"]), 64)
            self.assertTrue(item["url"].startswith("https://"))
        self.assertEqual(len(DEPENDENCIES), 3)
        self.assertEqual(len(LICENSES), 3)

    def test_cache_integrity_is_checked_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"artifact.zip"
            p.write_bytes(b"verified artifact")
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            self.assertEqual(obtain("https://example.invalid/never-used", digest, p), p)
            p.write_bytes(b"altered artifact")
            with self.assertRaisesRegex(ValueError, "hash diverso"):
                obtain("https://example.invalid/never-used", digest, p)

    def test_zip_path_traversal_rejected(self):
        for name in ("../outside", "/absolute", "C:/outside", "folder\\outside"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                archive=Path(tmp)/"bad.zip"
                with zipfile.ZipFile(archive,"w") as z:
                    z.writestr(name,b"bad")
                with self.assertRaises(ValueError):
                    extract_checked(archive,Path(tmp)/"destination")

    def test_regular_archive_keeps_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=Path(tmp)/"ok.zip"
            with zipfile.ZipFile(archive,"w") as z:
                z.writestr("lib/package/__init__.py",b"# test\n")
            target=Path(tmp)/"destination"
            extract_checked(archive,target)
            self.assertTrue((target/"lib/package/__init__.py").is_file())

    def test_non_pe_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"not.exe";p.write_bytes(b"not an executable")
            with self.assertRaises(ValueError):
                pe_info(p)


@unittest.skipUnless(PACKAGE.is_dir(), "Pacchetto Windows non assemblato in questo ambiente")
class WindowsPackageStaticTests(unittest.TestCase):
    def test_launcher_is_x64_gui(self):
        info=pe_info(PACKAGE/"BotLaneIQ.exe")
        self.assertTrue(info["x64"])
        self.assertEqual(info["subsystem"],2)

    def test_runtime_search_path_is_local_and_complete(self):
        lines=(PACKAGE/"runtime/python313._pth").read_text().splitlines()
        for needed in ("python313.zip",".","..","Lib/site-packages","import site"):
            self.assertIn(needed,lines)
        self.assertTrue((PACKAGE/"runtime/python313.zip").is_file())

    def test_complete_used_import_closure(self):
        audit=audit_runtime(PACKAGE)
        self.assertFalse(audit["unresolved_non_system_imports"])
        self.assertGreaterEqual(len(audit["reviewed_modules"]),20)

    def test_provenance_and_licenses_are_present(self):
        report=json.loads((PACKAGE/"DEPENDENCIES.json").read_text())
        self.assertFalse(report["windows_execution_tested"])
        self.assertEqual(report["python"],"3.13.17")
        for filename,_ in LICENSES:
            self.assertGreater((PACKAGE/"licenses"/filename).stat().st_size,500)
        self.assertTrue((PACKAGE/"licenses/Python-LICENSE.txt").is_file())

    def test_windows_pe_files_are_not_linux_placeholders(self):
        for rel in ("runtime/pythonw.exe","runtime/python313.dll",
                    "runtime/Lib/site-packages/PySide6/QtWidgets.pyd",
                    "runtime/Lib/site-packages/shiboken6/Shiboken.pyd"):
            self.assertTrue(pe_info(PACKAGE/rel)["x64"])


if __name__=="__main__":
    unittest.main()

