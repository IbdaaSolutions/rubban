# Proposed changes to the shared user-level orchestrators

`/akhiq.speckit-prepare` and `/akhiq.speckit-branch-delivered` live in the maintainer's user-level
Claude Code configuration, not in this repository, and another repository uses them too. Both files
were backed up before any edit, to a dated folder outside every folder Claude Code loads commands from.

## Applied (safe for every repository)

- `akhiq.speckit-prepare`: "You **MUST** consider the user input before proceeding (if not empty)."
  became "Take the user input into account if it isn't empty." (`akhiq.speckit-branch-delivered`
  already had the plain wording.)

## Proposed, not applied

These need the maintainer's decision, because they change behaviour in every repository that uses
the orchestrators.

1. **Where the checks live.** Both say the gate and fast checks "come from the repo's CLAUDE.md".
   Rubban's `CLAUDE.md` now points to the akhiq Project profile instead of repeating the commands.
   Proposed wording: "from `/akhiq.gate` where it exists, otherwise from the commands the repo's
   CLAUDE.md gives or points to".
2. **Fast checks after every task** (`branch-delivered` Phase 1, and `[V]` marking in `prepare`).
   Proposed: run the quick checks at `[V]` markers and gates only, and add `[V]` sparingly, to tasks
   that touch a safety rule or a seam (auth, launch arguments, member paths, the catalogue).
3. **The session goal** (`branch-delivered` Phase 0 step 1): drop the instruction to register a goal
   or pin it to the todo list. Current models keep a long task in view, and compaction keeps the
   task list.
4. **Bearings** (`branch-delivered` Phase 0 step 2): drop the mention of `/akhiq.bearings`, removed
   in Rubban. The step already works without it.
5. **Commit wording** (`branch-delivered` step 7): replace 'State "ready to commit"' with "Do not
   announce that the work is ready to commit; the repository's CLAUDE.md decides how work ends."
6. **Re-review after fixes** (`branch-delivered` step 5): re-run `/akhiq.review` over the delta of
   the fixes every time, not only when the fixes were substantial; a small fix can still be wrong.
7. **Output templates**: shorten the fixed report templates to the facts the maintainer reads:
   what was done, what failed or was deferred, and the questions.

## Other user-level findings, reported only

- A user-level image-generation skill whose description triggers in every project, though it
  serves one product only. Proposed: move it into that product's repository, or narrow its
  description.
- Four user-level skill links that point at folders which no longer exist.
- Two user-level skills that duplicate skills already provided by installed plugins (one identical,
  one an older copy).
