# Quickstart: validating 014

## Prerequisites

`uv sync` and `(cd board && npm install)`, as in CLAUDE.md.

## Automated

```bash
uv run pytest tests/contract/test_api_auth.py tests/unit/test_store.py
```

```bash
(cd board && npx vitest run tests/unit/palettes.test.tsx tests/unit/no-ui-literals.test.ts)
```

```bash
uv run python scripts/check_i18n_parity.py
```

Expected: everything passes. The palettes test now covers 6 palettes × 2 modes, the halo attribute and the Appearance groups.

## By hand (demo board)

1. Start the demo board, for example with `scripts/dev.sh demo --terminal`. Sign in.
2. Open the account menu. It shows:
   - Language;
   - Appearance, with a summary such as "Ember · System";
   - the Workspace heading (owner);
   - rub console;
   - Sign out.

   No swatches are inline.
3. Open Appearance:
   - The preview shows a tool card and a needs-you notice with halos.
   - Pick Matrix, then Dark, then Light: the board and preview re-colour at once.
4. Untick Glow around pop-ups: the preview halos go. Choose Comic style with the glow on: the board turns comic and the floating surfaces still glow.
5. Close the dialog: focus returns to the account button. Reload: the choices persist.
6. Open a terminal in Overlay form:
   - While it connects there is no halo.
   - Once connected, an accent-tinted halo appears.
   - Drag it: the halo follows and the drag stays smooth.
7. Trigger a permission request in the open conversation (demo). The inline notice glows in the needs-you colour inside its own frame.
8. Turn on reduced motion in the OS: there is no bloom. Turn on increased contrast: there is no halo.
9. Switch the board to Arabic: the menu, dialog, notes and summary read in Arabic and mirror.
