**What this changes and why**

**Checks** (see CONTRIBUTING.md)
- [ ] `npm test`
- [ ] `node scripts/bundle.mjs --check` (after editing `src/`, run `node scripts/bundle.mjs` and commit `workflows/*.js`)
- [ ] `CLAUDE_CONFIG_DIR="$(mktemp -d)" claude plugin validate . --strict`
- [ ] A CHANGELOG line, if users would notice the change
