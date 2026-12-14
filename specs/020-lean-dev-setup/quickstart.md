# Quickstart: verify the lean development setup

Run these from the repository root.

1. **No dangling references** (FR-004, SC-003). Each of these searches should print nothing:

   ```bash
   grep -rn -E 'akhiq\.(bearings|ralph|swarm)|python-engineer|board-engineer|docs-engineer|i18n-specialist|ultrathink' \
     --exclude-dir=specs --exclude-dir=node_modules --exclude-dir=target --exclude-dir=.git .
   ```

   ```bash
   grep -rn -E 'You \*\*MUST\*\* consider|run multiple passes|start every session|Always start sessions' \
     CLAUDE.md .claude .specify/memory --exclude-dir='speckit-*'
   ```

   The first search may match `docs/decisions.md` (D-49 records the removal; D-16 is marked as amended) and test docstrings that cite past review IDs. Read each test match: a docstring citing history is expected, anything else is a dangling reference.

2. **Checks table intact** (SC-004). This should print no output:

   ```bash
   git diff main -- .claude/skills/akhiq/SKILL.md | grep '^-| [PBRX][0-9]' | sed 's/^-//' > /tmp/old-rows
   git diff main -- .claude/skills/akhiq/SKILL.md | grep '^+| [PBRX][0-9]' | sed 's/^+//' > /tmp/new-rows
   diff /tmp/old-rows /tmp/new-rows
   ```

3. **Principles untouched** (FR-013). This should print nothing:

   ```bash
   section() { awk '/^## Core Principles/{p=1} /^## Development Workflow/{p=0} p'; }
   diff <(git show main:.specify/memory/constitution.md | section) <(section < .specify/memory/constitution.md)
   ```

   It compares the Core Principles and Platform Constraints sections whole. Read the rest of the diff by hand: lines may change only in the header, Development Workflow and Governance.

4. **Repository-wide checks** (SC-005):

   ```bash
   gitleaks dir . --no-banner --redact --config .gitleaks.toml
   ```

   ```bash
   uv run python scripts/check_private_data.py
   ```

   ```bash
   uv run python scripts/check_i18n_parity.py
   ```

   ```bash
   uv run pytest -q
   ```

5. **Size** (SC-002):

   ```bash
   wc -l CLAUDE.md .claude/skills/akhiq/SKILL.md .claude/skills/rubban-catalogue/SKILL.md .claude/commands/*.md .claude/agents/*.md
   ```

6. **Recall** (SC-006). In a fresh session, review an explicit range of a merged branch: from its merge base to the last commit before its review fixes. Check that the review re-finds the defects those fixes corrected.
