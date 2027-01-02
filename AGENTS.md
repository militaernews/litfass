# AGENTS.md

litfass is its own repository. The commit format is `type(scope): Description` (scope `litfass`),
English everywhere, no trailing period.

- `src/` is the web package; rebuild `dist/` with `bun run build` after changing it and commit `dist/`.
- `python/` and `server/` have their own pytest suites; run them from the repository root:
  `cd python && python3 -m pytest -q` and `cd server && python3 -m pytest -q`.
- The manager UI is part of the MilitärNews site in `frontend/src/routes/litfass/`; there is no
  separate site here. `vercel.json` disables standalone Vercel Git deployments: litfass deploys
  only as part of the `mn-sv` site.
- The Python server gets its shared strings from `ptb-kit` (keep `server/requirements.txt` on the
  latest release).
