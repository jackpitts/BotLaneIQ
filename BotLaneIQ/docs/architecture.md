# Architecture

This document describes the current 0.5.5 code. The scoring implementation is the balanced 0.5 engine; the 0.5.1–0.5.5 changes focused on client automation and presentation. No global empirical validation is implied by a version number.

## Module boundaries

| Area | Modules | Responsibility |
| --- | --- | --- |
| Application orchestration | `app_service.py`, `__main__.py` | Persistent settings, profiles, background jobs, eligible candidates, reference model gating and headless commands. |
| UI | `desktop.py`, `ui_widgets.py` | Qt widgets, configuration, draft page, detail views, worker signals. |
| Companion | `overview.py`, `overview_layout.py`, `overview_native.py` | Card rendering, geometry, Windows client-window tracking and independent preview. |
| Local client | `client_connection.py`, `client_status.py`, `lcu.py`, `draft_client.py` | Locate the lockfile, obtain sanitized read-only snapshots, infer draft lifecycle and occupied champions. |
| Role inference | `role_inference.py` | One-to-one assignment of visible enemy picks to lane roles. |
| Strategy | `strategy_v5.py`, `engine.py` | Contextual lane-plan scoring. The base engine provides shared catalog, validation, candidate generation, rule and explanation logic. Retaining it is necessary; it is not an abandoned second application. |
| Personal analysis | `personal_model.py`, `familiarity.py`, `evaluation.py`, `duo_model.py` | Automatic role-specific performance, familiarity, chronological evaluation and descriptive shared-game analysis. |
| Match data | `riot_client.py`, `timeline_frames.py`, `personal_store.py`, `storage.py`, `backup.py` | Official API access, approximate 15-minute metrics, SQLite storage, import, deduplication and migration/backup. |
| Reference analysis | `matchup_archive.py`, `reference_collect.py`, `reference_model.py` | Separate reference cohorts, descriptive statistics, bounded collection and statistical fitting. |

All recommendations use the same application service. The floating companion is a view, not a second recommendation engine.

## Live client and role inference

The app checks the remembered lockfile path, a bounded list of common Windows installations and the optional Riot install manifest. It reads the current port and password from the local lockfile on each connection. Local requests use HTTPS, verified certificates and a fixed loopback destination; Python 3.13 compatibility clears the strict X.509 flag for the LCU connection without disabling certificate or hostname verification. There are no League write endpoints or automated picks.

Only confirmed, visible enemy picks are considered. For a known set of picks, role inference compares assignments to top, jungle, mid, ADC and support (at most 120 assignments for five picks). `data/role_priors.json` supplies ordinal role compatibility weights from 1 to 5. They are editorial judgments, not play-rate measurements. The difference between the best assignment and alternative assignments determines whether a role is inferred or left unresolved. Incomplete drafts and unusual roles reduce confidence. Manual role corrections are limited to confirmed visible enemy champions and the current draft. Confidence is not calibrated as a probability.

The client is polled approximately every three seconds. Native tracking can check window position every 16 ms without rebuilding the recommendations. Stale or ended drafts clear the view. Supported queues are 400, 420 and 440 (Normal Draft, Ranked Solo/Duo and Ranked Flex). Other queues do not produce live draft recommendations. Native positioning and perceived fluidity depend on Windows/display configuration.

## Static knowledge

| File | Meaning |
| --- | --- |
| `data/champions_official.json` | 173 official identities from Data Dragon 16.24.1. |
| `data/knowledge.json` | 60 strategic profiles, 98 explicit synergies, 73 directional counters, trait definitions, difficulty and source metadata. |
| `data/role_priors.json` | Editorial role compatibility for all bundled identities. |
| `data/artwork_manifest.json` | Original artwork URLs and byte hashes. |

Specific rules describe the mechanic, advantage, condition and risk. Absence of a dedicated rule is a coverage limitation, not evidence that a matchup is neutral. The active engine uses generic traits as fallback. Updating Data Dragon identifiers or artwork does not validate the strategic rules or role weights. The knowledge catalog retains its own version and sources independent of the app version.

## Recommendation pipeline

1. **Eligibility:** apply mode, allowed roles, fixed allied picks, saved enabled pools, bans, occupied champions and the AP-carry option. An enabled empty pool yields no candidates. Unknown picks stay unknown.
2. **Strategy:** `StrategicEngine` compares plausible lane plans (poke, engage, sustained damage), wave control and opposing defenses. It uses a bounded contribution for named interactions rather than stacking redundant bonuses for the same play style. This produces the strategic score and its signed explanation terms.
3. **Personal evidence:** personal profile scores, recent familiarity and shared-game summaries are attached to each candidate. The optional performance adjustment has bounded weight. Familiarity is a separate ordering policy: practiced champions can receive priority when sufficiently close to the best strategic option (a one-point band in the current implementation). Shared history does not add a causal synergy bonus.
4. **Reference evidence:** descriptive records for the selected platform and patch can be shown regardless of model approval. The optional reference-model ordering requires the gate below, queue 420 and sufficient predictions for all candidates being compared.
5. **Presentation:** the top recommendation and alternatives show the internal index and selected contributions; details preserve the remaining terms, known conditions, warnings and data coverage. The numeric index is not a win probability. Ordering can differ from raw score ordering when familiarity or the reference ranking policy applies.

## Personal profile model

The importer keeps a player's observed ranked history and an approximate lane frame near minute 15 when available. Timelines may be missing, and games that end before that frame cannot provide it. Gold, CS and experience differences are stored only when obtainable; missing measurements are not imputed as zero.

The personal model compares role-appropriate groups of observations against the player's historical reference distributions, with patch-aware references when sufficiently populated. ADC and support use different groups. Recency weighting and effective sample size reduce overconfidence in old or sparse histories. The index is centered at an internal reference of 50. It requires at least five usable observations of the champion, twelve role observations and an effective sample size of three; even then confidence is heuristic. The observed performance summary does not infer a player's actual elo or judge every positional decision. Mastery and raw KDA are contextual rather than automatic proof of skill.

`familiarity.py` measures documented experience independently of performance. The user controls the pool, not a manual skill rating. `evaluation.py` builds a chronological training reference and compares later observed indices against simple baselines without using holdout outcomes to fit the earlier model. This evaluates consistency of an index, not whether choosing another champion would have won.

## Reference model and validation gate

The reference archive stores complete bot-lane compositions from accepted Ranked Solo/Duo matches. It is separate from the personal archive; historical rank is unknown. The model uses signed, regularized logistic contrasts for champion strength, allied pair effects, same-role matchups and crossed ADC/support interactions. It fits one observation per match and shrinks or excludes sparse features.

A cohort must match platform, patch, queue and source. Chronological training/holdout is approximately 75/25 with at least 1,500 training and 500 test games. Training must precede the holdout; duplicate IDs and invalid cohort contexts are rejected. Both sets must have variable outcomes. The full model must beat neutral and champion-only baselines on **both** Brier score and log loss by the explicit margin in `reference_model.py`. A candidate prediction also requires sufficient champion and interaction counts. A changed reference cohort invalidates the previously applicable model until fitting/validation is repeated.

The gate is a conservative software decision, not a scientific certification, significance test or proof of generalization to a different patch, rank distribution or player. No trained global model ships with the source. It is possible that the available sample never clears the gate; in that case the strategic engine remains available. The current implementation does not integrate an external LLM or OP.GG data.
