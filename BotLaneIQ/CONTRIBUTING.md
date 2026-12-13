# Contributing

The project is in development. Review the repository's licensing status in [README.md](README.md) before reusing or distributing code. Contributions should be discussed with the maintainer; no open-source license has been selected yet.

## Changes

- Start from the current source, not a previous installation or generated update ZIP.
- Keep UI, local client access, strategy and data storage separated. Preserve the existing profile schema unless an explicit migration with a verified backup and tests is provided.
- Explain strategic rules with a concrete ability interaction, condition, source and risk. Do not assert that an editorial score is a win rate. Do not optimize the ranking around a single favored champion or a private player history.
- Use synthetic fixtures and mocked API responses in automated tests. Run `python -m unittest discover -s tests -v` and include the actual results, including skips.
- Document public-facing changes in `CHANGELOG.md`; update the relevant consolidated guide instead of creating per-session audit or hotfix documents.

Never include account data, keys, lockfiles, personal databases, raw match payloads or screenshots with identifying information in a commit, pull request or issue. Do not add hidden-information features, automated gameplay actions or certificate-verification bypasses.
