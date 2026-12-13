"""Explicit repository/release file lists. Never walk a user's local data directory."""
from pathlib import Path
import shutil
import json

ROOT = Path(__file__).resolve().parents[1]
APP_ROOT_FILES = (
    'desktop.py', 'requirements.txt', 'run-windows.bat', 'README.md',
    'THIRD_PARTY_NOTICES.md', 'README.it.md', 'CHANGELOG.md', 'CONTRIBUTING.md', 'SECURITY.md',
)
STATIC_DATA = ('artwork_manifest.json', 'champions_official.json', 'knowledge.json',
               'role_priors.json', 'riotgames.pem')
STATIC_DIRS = {'portraits': {'.png'}, 'splashes': {'.jpg'},
               'brand': {'.png', '.svg', '.ico'}, 'ui': {'.svg'}}
SOURCE_ROOT_FILES = ('.gitignore', '.gitattributes', '.editorconfig')


def safe_files(directory, suffixes):
    """Only flat, non-hidden, regular source files; no generated subtrees."""
    return sorted(p for p in directory.iterdir() if p.is_file() and not p.is_symlink()
                  and not p.name.startswith('.') and p.suffix.lower() in suffixes)


def app_files(root=ROOT):
    root = Path(root)
    files = [root / p for p in APP_ROOT_FILES]
    files += safe_files(root / 'botlane', {'.py'})
    files += [root / 'data' / p for p in STATIC_DATA]
    artwork = json.loads((root/'data/artwork_manifest.json').read_text(encoding='utf-8'))
    for asset in artwork['assets']:
        rel = Path(asset['path'])
        if (len(rel.parts) != 3 or rel.parts[0] != 'data' or rel.parts[1] not in ('portraits', 'splashes')
                or '..' in rel.parts or rel.suffix.lower() not in STATIC_DIRS[rel.parts[1]]):
            raise ValueError('Unsafe artwork manifest path.')
        files.append(root/rel)
    files += [root/'data/brand'/n for n in ('app.ico','app-icon.png','app-icon.svg','mark.svg',
                                           'mark.png','mark-dark.svg','mark-dark.png')]
    files += [root/'data/ui'/n for n in ('check.svg','chevron-up.svg','chevron-down.svg')]
    files += safe_files(root/'docs', {'.md'})
    files += [p for p in (root/'LICENSE', root/'LICENSE.md', root/'LICENSE.txt') if p.is_file()]
    if any(not p.is_file() or p.is_symlink() for p in files):
        raise ValueError('Missing or unsafe application file.')
    return files


def source_files(root=ROOT):
    root = Path(root)
    files = app_files(root) + [root / p for p in SOURCE_ROOT_FILES]
    for folder, suffixes in (('docs', {'.md'}), ('tools', {'.py', '.c', '.in'}),
                             ('tests', {'.py'})):
        files += safe_files(root / folder, suffixes)
    files += [root / '.github/workflows/ci.yml', root / '.github/ISSUE_TEMPLATE/bug_report.md']
    # Include the owner's license if one has been chosen later.
    files += [p for p in (root/'LICENSE', root/'LICENSE.md', root/'LICENSE.txt') if p.is_file()]
    if any(not p.is_file() or p.is_symlink() for p in files):
        raise ValueError('Missing or unsafe repository file.')
    return sorted(set(files))


def copy_application(destination, root=ROOT):
    root, destination = Path(root), Path(destination)
    for path in app_files(root):
        target = destination / path.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
