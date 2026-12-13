# Security

BotLane IQ handles local League credentials and personal match observations. Treat the source repository and its issues as potentially public, even when developing privately.

## Do not share

- Riot API keys, account tokens, environment files or League lockfile contents.
- Personal SQLite databases, reference collection inputs, real account IDs, raw match/timeline payloads, and unreviewed analysis reports or logs.
- Screenshots showing API keys, Riot identifiers, local account paths or other identifying details.

If a key is exposed, revoke/rotate it through the provider and remove the exposure. Removing a committed secret from the latest revision does not remove it from Git history, forks or caches. Review the entire history before making a repository public.

## Reporting a vulnerability

Contact the repository maintainer privately through a suitable private channel or GitHub private vulnerability reporting if enabled. No public security contact is configured in this source snapshot. Do not post a proof of concept containing credentials or personal data in a public issue. Provide the affected version, a minimal synthetic reproduction and the expected/actual behavior.

## Trust boundaries

The app uses a read-only local HTTPS connection to League with certificate verification, and official Riot hosts for authorized data collection. Do not disable TLS, accept remote lockfile locations, or expand LCU access to hidden identities or write actions. Build runtime dependencies from verified official artifacts; inspect package manifests and keep generated archives outside Git.

The current version is a development preview, not a security-certified product. There is no promise of support or automatic updates.
