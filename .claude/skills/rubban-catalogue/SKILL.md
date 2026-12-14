---
name: rubban-catalogue
description: How to add or change user-visible strings in Rubban's shared catalogue (`i18n/`), board or CLI — parity across every locale folder, each language composed for its reader rather than translated (Constitution XI, XI-b), RTL-aware, and who writes non-English entries (`language_writer`). Use whenever a catalogue key is added, renamed, reworded or removed.
---

# Writing Rubban's catalogue

Every user-visible string on the board and in the CLI comes from the one shared catalogue under
`i18n/`, one folder per locale (`_`-prefixed files are metadata). A key lands in **every** locale in
the same change (Principle XI).

## Parity is across every locale

A locale is active when its folder exists. List the folders from disk each time; never assume which
locales exist or how many. `en` and `ar` ship first, but nothing may depend on that. Adding a key to
two locales only is the usual failure. The parity check is R2 in the akhiq Project profile
(`uv run python scripts/check_i18n_parity.py`); it proves presence, not meaning.

## Write for the language (XI-b)

The source of a string is the concept, not the English wording. For each key, know the concept, the
reader and the surface (button, error, heading, help text), and compose each locale's entry in that
language for that reader.

- **Reuse first.** Search the catalogue before adding a key. One concept, one key; one concept, one
  term per locale. A semantic duplicate is a defect.
- **Never a placeholder.** Never copy English, or any other locale, into a locale to fill it: parity
  would pass and the UI would ship untranslated.
- **If you cannot compose a locale well, say so** to the maintainer with the concept, reader and
  surface. Never guess, never transliterate. A properly composed string no native reader has confirmed
  yet is allowed; report it as unconfirmed.
- Named interpolation only; never assemble sentences from fragments. Plurals follow each locale's
  own CLDR categories (Arabic uses all six, others fewer).
- Direction, plural rules and number and date formats come from locale data. No code or key branches
  on a specific language code.
- Not translated: member names, paths, commands, session names, Claude's output, the terminal,
  machine-readable output, log keys, protocol values.
- Non-Latin text in files is real Unicode in logical order, never a display-shaped or reordered form.

## Who writes non-English entries

The Project profile's `language_writer` row decides (D-16, amended by D-49):

- `claude` (the default): you compose the entries yourself, following the rules above.
- An external CLI such as `gemini`: send it the concept, reader, surface and the agreed terms for each
  key, and ask it to *write* the entry in that language. Review its output against the rules above
  before it goes in the catalogue. If the CLI is unavailable, say so and compose it yourself, marked
  unconfirmed.

When done, run R2 and report it with the profile's result vocabulary, plus the keys added, the keys
reused and any entries left unconfirmed.
