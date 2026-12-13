# Third-party notices and licensing

The project source and original BotLane IQ geometric mark are distinct from third-party materials. No project-wide software license has been chosen. Before publishing an open-source release, the owner must select an appropriate license and clarify rights to the code, assets and branding. No permission to relicense third-party work is implied.

## Riot Games

The bundled champion identities, portraits and base-skin splash artwork originate from Riot Games Data Dragon. The static data is versioned at 16.24.1 for the portraits and catalog. Splash URLs are unversioned; `data/artwork_manifest.json` records exact source URLs and SHA-256 hashes. `data/knowledge.json` and `data/role_priors.json` include sources for editorial strategic and role descriptions. Riot's developer documentation identifies game-specific static data as a permitted category for third-party developer products, subject to the applicable policies and terms.

`data/riotgames.pem` is the public League Game Engineering CA certificate used to verify the local client, not a private key or a credential. It is not installed into the operating system trust store. The app retains local certificate and hostname verification.

Relevant official resources:

- [League developer documentation / Data Dragon](https://developer.riotgames.com/docs/lol)
- [Riot general policies](https://developer.riotgames.com/policies/general)
- [Product registration and API key requirements](https://developer.riotgames.com/docs/portal)

BotLane IQ is not endorsed by Riot Games and does not reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games and all associated properties are trademarks or registered trademarks of Riot Games, Inc.

## Runtime dependencies

The source repository does not redistribute Python/Qt binaries. `requirements.txt` pins the desktop dependencies; `tools/build_windows_portable.py` identifies official downloadable runtime artifacts by version and hash.

| Component | Version used for portable build | Upstream license/source information |
| --- | --- | --- |
| Python | 3.13.17 embedded x64 | [Python release and PSF notices](https://www.python.org/downloads/release/python-31317/) |
| PySide6 Essentials | 6.8.3 | [PyPI metadata](https://pypi.org/project/PySide6-Essentials/6.8.3/), [Qt for Python sources](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.8.3) |
| Shiboken6 | 6.8.3 | [PyPI metadata](https://pypi.org/project/shiboken6/6.8.3/), [Qt for Python sources](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.8.3) |
| Qt | 6.8.3 (included with the relevant wheel) | [Corresponding Qt sources](https://download.qt.io/archive/qt/6.8/6.8.3/single/) |
| Zig / MinGW-w64 runtime objects | Compiler supplied by builder | [Zig license](https://ziglang.org/license/), compiler distribution notices. |

PySide6 Essentials and Shiboken6 are offered under the licensing alternatives specified by their upstream distributions. The portable builder retains wheel metadata, dynamic library layout, Python notices and the upstream license texts it downloads, as well as compiler notices. Anyone distributing a binary package must independently comply with the applicable license terms, including any corresponding source and replacement/relinking obligations. Do not treat these notices as a complete legal clearance of a build.

## User interface and other products

The companion uses the project's own code, artwork from Riot, and an original project mark. No third-party trainer executables, source, logos or reference screenshots are included. The current visual design was developed from a UI reference; review visual distinctiveness and any applicable third-party rights before a public launch. System typefaces are selected at runtime; no font files are bundled.
