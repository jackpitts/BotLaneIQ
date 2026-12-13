<p align="center">
  <img src="data/brand/app-icon.png" alt="BotLane IQ logo" width="84" />
</p>

<h1 align="center">BotLane IQ</h1>
<p align="center">An explainable draft companion for League of Legends bot lane.</p>
<p align="center">
  <img src="https://img.shields.io/badge/version-0.5.5-202b38" alt="Version 0.5.5" />
  <img src="https://img.shields.io/badge/platform-Windows%20x64-202b38" alt="Windows x64" />
  <img src="https://img.shields.io/badge/Python-3.13-202b38" alt="Python 3.13" />
  <img src="https://img.shields.io/badge/status-development-d9b77d" alt="Development preview" />
</p>
<p align="center"><a href="README.it.md">Italiano</a> · <a href="docs/architecture.md">Architecture</a> · <a href="docs/development.md">Development</a></p>

## Overview

BotLane IQ is a local desktop application that helps ADC and support players compare draft options. It follows the League client, identifies the visible bot-lane matchup, and displays a recommended pick with two alternatives in a compact companion panel.

The recommendation engine combines champion interactions, lane plans, champion pools and automatically measured player familiarity. Historical performance and reference match statistics are separate sources of evidence. A recommendation score is **an internal index, not a predicted win rate**.

The interface is currently in Italian. The software is a development preview for local testing, not an officially approved public Riot product. The repository contains source code and game-specific static assets; it does not contain real player histories, API keys, trained reference models or Windows runtime binaries.

## Features

| Feature | What it does |
| --- | --- |
| Live draft | Reads confirmed picks and bans from the local client, automatically excluding unavailable champions. Supports Normal Draft, Ranked Solo/Duo and Ranked Flex. |
| Role inference | Re-evaluates enemy ADC/support assignments as visible picks change; ambiguous roles can be corrected. |
| Draft companion | A floating, dockable panel with artwork, a primary recommendation, two alternatives, score contributions and matchup details. |
| ADC / support / duo | Compare a single role or a pair, including allowed AP carries. |
| Personal profiles | Save champion pools and import Ranked Solo/Duo history; no self-assigned skill ratings. |
| Familiarity and performance | Separate recent experience from observed historical performance, with data coverage and uncertainty. |
| Matchup archives | Collect or import permitted reference games separately from personal observations; filter by platform and patch. |
| Experimental statistical model | Fit regularized matchup effects and require chronological validation before using them to order recommendations. |
| Local-first storage | SQLite databases, persistent settings, deduplication and backup tools. |

## Quick start (from source)

**Requirements:** Windows 10/11 x64, Python 3.13 x64, the League client for live draft mode, and an appropriate Riot API key only for history/reference collection. The companion's Windows positioning uses native window APIs. The application does not need an API key to read the local draft or calculate strategic recommendations.

Download or clone this repository into a folder, then open a terminal in that folder:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe desktop.py
```

Using the environment's Python directly avoids changing PowerShell execution policies. If you have a separately built portable Windows package, extract the complete ZIP and run `BotLaneIQ.exe`. `run-windows.bat` can also launch a bundled runtime. Native executable packaging is documented in [Development](docs/development.md); no executable is committed to this repository.

### First run

1. Open **Impostazioni → Profili e storico**. Select **Nuovo profilo…**, enter your Riot ID (`Name#TAG`), choose the actual server and save. Repeat for your duo partner if needed.
2. In **Pool ADC / Pool support**, choose champions and enable **Limita i suggerimenti ai campioni selezionati** if you want to restrict picks. Save, then select the profiles and mode on the Pick page.
3. For personal history, enter your own permitted API key in the local app and start a small synchronization batch with timelines enabled. The key is not saved by the app. A new profile can obtain lane metrics during its initial import.
4. Open League. The app attempts to locate and follow the client automatically. If discovery fails, select the League `lockfile` once under **Impostazioni → App e dati**. Its path is remembered; its credentials are not.
5. Enter a supported champion select. The companion updates with visible picks. Use the `⋯` menu to correct an enemy role, change recommendation mode or re-dock the panel.

To inspect the panel without joining a queue, use **Impostazioni → App e dati → Preferenze del consiglio → Anteprima panoramica**. The preview uses demonstration data, not a live draft.

## How recommendations work

```text
Visible client draft ──→ Role inference ──→ Eligible champions
                                              │
Champion knowledge ──→ Contextual strategy ───┤
Personal history ────→ Familiarity/performance┤
Reference archive ───→ Validation-gated model ┤
                                              ▼
                                  Ranked options + explanations
```

- The strategic catalog covers 60 champions, 98 explicit synergies and 73 directional counter interactions. Champion identification and role priors cover the 173 entries in the bundled Data Dragon 16.24.1 catalog. The catalog is editorial, not calibrated for the live patch.
- The active strategy compares lane plans (poke, engage and sustained combat) and their counters. Familiarity can prioritize a practiced champion within a narrow strategic band. The performance adjustment is experimental.
- Reference games are not bundled. The statistical model starts inactive. It requires a matching platform/patch cohort, at least 1,500 training games and 500 chronological holdout games, better holdout metrics than its baselines, and adequate coverage of the compared candidates. A pass is not proof of causal improvement in ranked games.

See [Architecture](docs/architecture.md) for formulas, module boundaries and limitations, and [Data & privacy](docs/data-and-privacy.md) for collection and backup instructions.

## Project layout

```text
BotLaneIQ/
├── desktop.py              Qt desktop entry point
├── botlane/                Engine, client integration, models and UI components
├── data/                   Static champion knowledge, artwork and branding
├── tests/                  Synthetic fixtures and regression tests
├── tools/                  Asset retrieval, reference collection and Windows packaging
├── docs/                   Architecture, data handling and development guide
├── .github/                CI and issue template
├── requirements.txt        Pinned desktop dependencies
└── run-windows.bat         Optional Windows launcher script
```

## Development and testing

The computational backend uses the Python standard library. The desktop uses PySide6 Essentials and Shiboken. Run the tests from the repository root:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The tests use temporary directories, synthetic observations and mocked Riot/LCU responses. They do not require your real account or key. GUI tests are skipped if Qt is unavailable; Windows package tests require an assembled runtime. The included GitHub Actions workflow runs core tests on Linux and desktop tests on Windows with Qt installed. It does not publish binaries or call Riot.

See [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/development.md](docs/development.md).

## Data, safety and limitations

- The application reads the local client; it does not lock in champions, modify game memory, inject into League or reveal hidden opponent identities.
- Role confidence is heuristic, and the LCU is an unsupported interface that may change.
- The scores and observed win rates do not establish how a different pick would have performed. Reference sampling is not automatically representative of the ranked population; historical player rank is unknown.
- No live patch or global reference database is automatically supplied. The reference patch is selected in settings.
- Profile backups and analysis exports may contain private information. Never commit them to GitHub. See [SECURITY.md](SECURITY.md).

## Project status, licensing and Riot attribution

The project's own source-code license has **not yet been selected**. The repository is prepared for review and does not grant an open-source license by itself. Third-party assets and dependencies retain their respective terms; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Before operating or distributing the product publicly, register it through the [Riot Developer Portal](https://developer.riotgames.com/), declare its use of the LCU and confirm the applicable product approval and API access. Development and personal keys are for their permitted non-public uses, not public production or open beta traffic. Review the [general policies](https://developer.riotgames.com/policies/general), [League documentation](https://developer.riotgames.com/docs/lol) and [key requirements](https://developer.riotgames.com/docs/portal). Public distribution also needs a review of third-party intellectual property, the companion's visual design and dependency obligations.

BotLane IQ is not endorsed by Riot Games and does not reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games and all associated properties are trademarks or registered trademarks of Riot Games, Inc.
