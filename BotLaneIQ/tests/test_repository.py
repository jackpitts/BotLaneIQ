"""Repository hygiene and asset integrity, using only synthetic inputs."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import zipfile

from tools.project_files import ROOT, app_files, source_files
from tools.package_release import make_zip, runtime_files


class RepositoryTests(unittest.TestCase):
    def test_artwork_matches_manifest(self):
        manifest = json.loads((ROOT/'data/artwork_manifest.json').read_text(encoding='utf-8'))
        for entry in manifest['assets']:
            with self.subTest(asset=entry['path']):
                file = ROOT/entry['path']
                self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), entry['sha256'])
                self.assertEqual(file.stat().st_size, entry['bytes'])

    def test_source_has_ci_docs_tests_but_no_generated_artifacts(self):
        names = {p.relative_to(ROOT).as_posix() for p in source_files()}
        self.assertIn('.github/workflows/ci.yml', names)
        self.assertIn('README.md', names)
        self.assertIn('tests/fixtures_personal.py', names)
        self.assertIn('docs/architecture.md', names)
        self.assertNotIn('APPLICATION_RELEASE.json', names)
        self.assertNotIn('RUNTIME_SHA256.json', names)
        self.assertFalse(any(Path(p).suffix in ('.sqlite', '.db', '.exe', '.zip', '.pyc') for p in names))

    def test_source_and_app_exclude_unrelated_local_files(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp)/'repo'
            for p in source_files():
                d = dest/p.relative_to(ROOT)
                d.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p,d)
            for name in ('profiles.sqlite', 'data/.env', 'data/portraits/unlisted.png',
                         'private/notes.md', 'docs/diagnostic.json', 'tests/__pycache__/x.pyc',
                         'dist/release.zip', 'lockfile', 'reference-model.json'):
                p = dest/name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b'fake private file')
            public = {p.relative_to(dest).as_posix() for p in source_files(dest)}
            app = {p.relative_to(dest).as_posix() for p in app_files(dest)}
            self.assertNotIn('profiles.sqlite', public)
            self.assertNotIn('data/.env', public)
            self.assertNotIn('data/portraits/unlisted.png', public)
            self.assertNotIn('private/notes.md', public)
            self.assertNotIn('docs/diagnostic.json', public)
            self.assertNotIn('tests/__pycache__/x.pyc', public)
            self.assertNotIn('dist/release.zip', public)
            self.assertNotIn('lockfile', public)
            self.assertNotIn('reference-model.json', public)
            self.assertFalse(any(p.startswith('tests/') or p.startswith('tools/') for p in app))

    def test_runtime_manifest_inputs_reject_local_databases(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'runtime').mkdir()
            (root/'runtime/python313.dll').write_bytes(b'demo')
            self.assertEqual([p.name for p in runtime_files(root)], ['python313.dll'])
            (root/'runtime/profiles.sqlite').write_bytes(b'not for release')
            with self.assertRaises(ValueError):
                runtime_files(root)

    def test_zip_contains_only_passed_members(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'README.md').write_text('Example',encoding='utf-8')
            (root/'private.sqlite').write_bytes(b'not for release')
            target=root/'sample.zip'
            make_zip(target, [(root/'README.md','BotLaneIQ/README.md')])
            with zipfile.ZipFile(target) as z:
                self.assertEqual(z.namelist(), ['BotLaneIQ/README.md'])
                self.assertIsNone(z.testzip())


if __name__ == '__main__':
    unittest.main()
