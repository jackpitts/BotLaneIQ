# Data, collection and privacy

BotLane IQ stores its working data locally. This is a technical description of the development build, not a claim of regulatory compliance or a substitute for a reviewed public privacy policy.

## Local storage

Windows uses `%LOCALAPPDATA%\BotLaneIQ`. On other platforms the default is `$XDG_DATA_HOME/BotLaneIQ` (or `~/.local/share/BotLaneIQ`). You can run with a separate data directory for tests:

```powershell
.\.venv\Scripts\python.exe desktop.py --data-dir "$env:LOCALAPPDATA\BotLaneIQ-Test"
```

| Local file | Contents |
| --- | --- |
| `profiles.sqlite` | Profile names, Riot ID, resolved PUUID, pool, match identifiers, observations, mastery, sync cursors, preferences and client paths. Contains personal data. |
| `matchups-personal.sqlite` | Complete lane compositions derived from available personal match contexts. |
| `matchups-reference.sqlite` | Reference cohort, with a SHA-256 digest of the match ID for deduplication, four champion IDs, patch, platform, queue, time, duration and outcome. No stored player names or PUUIDs in the lane archive. The hash is not a guarantee of anonymity. |
| `reference-model.json` | Locally fitted model, coverage and validation results. Created only when training is requested. |
| `reference-collection-log.jsonl` | Limited local collection summaries. |
| `draft-snapshots.jsonl` | Optional local snapshots of visible draft choices, role estimates and recommendations. Off by default. |

The public repository contains none of these files. All current test histories are generated from synthetic fixtures. Old personal databases are not part of the application bundle.

## Network and credentials

The development build communicates with the local League client over loopback HTTPS and with official Riot API hosts when the user requests data synchronization or collection. The asset retrieval/build scripts fetch official static assets or pinned dependencies when explicitly run. No LLM service or analytics telemetry is integrated.

Enter your authorized Riot key only in the local application. The GUI clears the field when the operation begins, and the key is not written to the databases. Some command-line operations accept a key from `RIOT_API_KEY` or a password prompt; use the prompt rather than a committed file. The lockfile contains temporary credentials and must never be copied into an issue, log or source repository. Only the path and optional CA path are saved. Do not disable TLS checks to fix connection problems.

## History import

In **Impostazioni → Profili e storico**, save a profile with Riot ID and the correct platform. Synchronization requests queue 420 (Ranked Solo/Duo), imports the player-specific observations and optionally reads the timeline. The importer deduplicates games and can enrich incomplete old records. The approximate 15-minute frame is selected within a bounded tolerance when present. Short or malformed games, missing roles and missing metrics are treated separately.

Start with a small batch and inspect the report. Continue from the saved cursor for older games; use **Riparti dalle recenti (0)** to check for newer games. A completed page sequence means the requested history has ended, not that every career game was accessible. Do not share real match JSON or timeline files publicly.

## Reference collection and model

The reference archive is cumulative and separate from profile synchronization. It starts empty. Authorized Match-V5 JSON can be imported, or **Raccogli riferimento Riot (sperimentale)** can collect a limited sample from League-V4 ladder entries and their histories. Use it only within the permissions of your registered product/key. The rank selected in collection is the rank at selection time, not necessarily the rank of historical matches. Repeated matches are deduplicated and the sample is not automatically representative.

Use the controls under **Impostazioni → App e dati → Dati matchup**:

1. Check **Copertura dati** and choose the intended platform/patch. The patch field is not detected from the client.
2. Collect or import a small permitted batch to verify the response and inspect the coverage. The app handles rate limits; do not circumvent them or run repeated uncontrolled collectors.
3. Accumulate a coherent sample. The current implementation can index and fit up to 50,000 rows per platform/patch; greater coverage requires reviewing the implementation rather than assuming it supports arbitrary volume.
4. Use **Valida modello** for that context. A minimum of 2,000 compatible games is needed for the initial 1,500/500 split; ties at the time boundary can require more. The model must pass its holdout gate. Enable the experimental reference ranking only if you intend to use an applicable validated model. See [Architecture](architecture.md).

No supplied API key, external data source or public reference corpus is included. This is not a hosted analytics service and not a mechanism for redistributing match data to third parties.

## Backup, restore and deletion

The GUI's **Esporta backup SQLite** exports `profiles.sqlite` only. To back up reference data, models and settings together, close the application (including background collection) and copy the entire data directory to a private location. Do not copy active SQLite files without a consistent backup procedure. Older profile schema migrations create a verified pre-migration backup.

For restoring a profile backup before launch:

```powershell
.\.venv\Scripts\python.exe desktop.py --restore "C:\path\to\backup.sqlite"
```

The app checks backup integrity/schema and retains the replaced database. To remove local histories, close the app first and manage the local data directory and any copies you made. A fresh data directory starts without accounts. Deletion of local copies does not delete history from Riot.

Analysis exports remove direct account and match IDs, but **include profile display names and aggregate statistics**. Treat them as private unless deliberately sanitized. Logs, screenshots, seeds, databases and generated reports are excluded from Git by convention and `.gitignore`; a custom filename can still evade a pattern, so inspect `git status` before every commit.
