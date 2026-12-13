# Development and releases

## Setup

Target platform: Windows x64. Python 3.13 is the recommended interpreter; the pure Python backend is also testable on Linux. Use a virtual environment and install `requirements.txt` for Qt. Start with `python desktop.py` from the repository root.

The `botlane` package and `data` paths are intentionally kept compatible with the 0.5.5 desktop layout. Static artwork, the original project mark and the public Riot CA certificate are kept in the source tree. Runtime dependencies are not vendored in Git.

## Tests

```shell
python -m unittest discover -s tests -v
```

Qt tests use the offscreen platform and are skipped if PySide6 is unavailable. The test suite creates fictional profiles and synthetic Match-V5-shaped responses, not live API requests. A separate set of tests inspects an assembled Windows package if `BOTLANE_WINDOWS_PACKAGE` points to it; these are static PE/dependency tests, not execution on Windows. The included CI runs the same suite on Linux and on Windows with the pinned Qt libraries. No credentials are needed in CI.

Useful headless commands (from the repository root):

```shell
python -m botlane --help
python -m botlane knowledge
python -m botlane matchup-status
python -m botlane recommend --mode adc --ally-support Nautilus --enemy-adc Caitlyn --enemy-support Lux
```

The CLI is for local development/inspection. The live desktop draft itself is automatic-only except for correction of enemy roles. Use `--data-dir` before a subcommand to isolate experiments from real local data.

## Asset maintenance

The catalog includes Data Dragon 16.24.1 identities. Champion artwork is retained for offline display with its manifest. The following explicit tool can retrieve missing images from Riot's public static-data CDN:

```shell
python tools/fetch_champion_assets.py
```

This is not a patch updater for the strategy model. Review changed asset hashes, source terms, role priors and knowledge independently. Splash URLs are unversioned. Do not replace source references with unsupported win rates or fabricate new data. See [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## Build a portable Windows x64 package

Use a trusted Zig compiler installation (the previous build used 0.14.1) and a clean checkout. The build downloads pinned, hash-checked Python 3.13.17 embedded x64, PySide6 Essentials 6.8.3 and Shiboken 6.8.3, along with third-party notices. It does not execute the downloaded Windows runtime on the build host.

```shell
python tools/build_windows_portable.py --output build/runtime --cache build/cache --zig /path/to/zig
python tools/build_branded_launcher.py --zig /path/to/zig --output build/launcher
python tools/package_release.py --runtime-bundle build/runtime --launcher-dir build/launcher --output dist
```

On Windows, replace `/path/to/zig` with the full path to `zig.exe`, quoting spaces. Output directories must be new or empty where required. `build_windows_portable.py --include-app` can also copy the current application into its output for local checks. The final package command copies only the runtime, notices, launcher and explicit application file list. It generates Windows, update and source ZIPs plus SHA-256 checksums. The update archive is for an installation with the same verified runtime; prefer a complete release when changing runtime versions.

Do not pass an installation containing user files as `--runtime-bundle`. The source/release file lists exclude private databases, old audits, build output and arbitrary root files. Runtime bytes must match the clean builder manifest. The manifests (`DEPENDENCIES.json`, `DEPENDENCY_AUDIT.json`, `RUNTIME_SHA256.json`, `APPLICATION_SHA256.json`) belong to generated packages, not source control. The app version is defined in `botlane/__init__.py`.

Before distributing binaries, review the corresponding dependency licenses/source requirements. The build tooling retains third-party notices but does not constitute a legal audit of redistribution. Full native builds require external dependencies and a real Windows smoke test; the current repository cleanup is not a newly executed portable build.

## Release checklist

- Use a clean checkout; confirm the repo and archives contain no accounts, private data, keys, lockfiles, raw API payloads or diagnostics. Review the assets and licensing status.
- Run tests and inspect skips. Test the actual app on Windows: fresh installation, saved-profile reopen, timeline import, preview, live client detection, role correction and draft reset. Check both x64 runtime dependencies and visual placement on relevant DPI/monitor configurations.
- Confirm the active recommendation model and the real data coverage. Do not claim a calibrated win probability, validated role accuracy or measured improvement in ranked outcomes unless supported by evidence.
- Keep release history concise in `CHANGELOG.md`. Generate builds and manifests outside source control (`build/` and `dist/`). Store reviewed binaries in GitHub Releases rather than committing them to the source tree.
- Before public release, declare the LCU integration and register/review the product with Riot; secure the correct API access and verify the current game/developer policies. Do not use shared development/personal keys to operate a public application or an open beta. Review distribution rights, branding and the source-code license. Riot's production-key process generally requires a working product/site and user flows, not a GitHub repository alone. Add reviewed terms/privacy information and obtain appropriate approvals before launching a public service.

The source repository is ready for private review; this documentation does not assert that the project has been approved or cleared for unrestricted public distribution.
