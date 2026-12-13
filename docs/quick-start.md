# BotLane IQ Quick Start

[Project overview](../README.md) · [Architecture](architecture.md) · [Development](development.md)

BotLane IQ is a local League of Legends desktop app for ADC and support players. It follows champion select and recommends picks based on the visible matchup and saved champion pools. The overview shows the top pick, two alternatives and a button to compare them in detail.

## Run from source

On Windows x64, install Python 3.13 and open a terminal in the repository folder.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe desktop.py
```

See the [development guide](development.md) to build the Windows executable and runtime. To preview the panel outside a queue, select **Settings → App & Data → Recommendation Preferences → Overview Preview**.

## Set up your draft

- **Profiles & History.** Create a profile with your full Riot ID and platform. Save a champion pool for each role and optionally sync Ranked Solo/Duo history with timelines. Enable the pool filter to restrict recommendations to those champions.
- **Pick.** Select the ADC and support profiles and choose your mode. The draft comes from the League client. Use the role controls to correct enemy ADC and support assignments.
- **App & Data.** If the app cannot find League automatically, select its `lockfile` once. The app remembers the path. Keep the file contents private.
- **Overview.** The panel appears during champion select for Normal Draft, Ranked Solo/Duo and Ranked Flex. Its menu lets you correct roles, change modes, reattach to the client or hide the overview. **Matchups** opens the full comparison.
- **Performance.** Review your history, familiarity and personal index. The app derives these values from imported games.
- **Your Duo.** Analyze shared matches. Older observations with no team information are marked as unverified.

Local pick reading works without an API key. An authorized Riot key is required for operations that call the official API, such as history sync. Enter it in the local app.

## Read the recommendations

The **0–100 index** compares candidates in the current draft. It accounts for lane plans, ability interactions, bans, availability and familiarity. The strategic weights are editorial and have yet to be validated on a real player population. Enemy role confidence is heuristic. You can correct an ambiguous assignment.

The reference archive is separate from personal games. Experimental Riot collection adds and deduplicates games to build a comparison sample. The app ships without a trained model. Using a statistical model requires enough data for the same patch and platform, a successful chronological holdout evaluation and adequate coverage. See [Data and privacy](data-and-privacy.md).

## Back up your data

Matches and preferences live outside the program folder, in `%LOCALAPPDATA%\BotLaneIQ`. **Export SQLite backup** saves the profile database. For a full backup including separate matchup archives, close the app and copy the entire data folder to a private location.

The source archive contains code, static assets and synthetic tests. Keep personal histories, credentials and private reports out of Git.

## Project status

Version 0.5.5 is a development preview. Review [third-party notices](../THIRD_PARTY_NOTICES.md) and the [development guide](development.md) for licensing and distribution. BotLane IQ is an independent project. Riot Games does not endorse or sponsor it.
