# Board UI contract (008)

- **StatusBar** (thread), after the model:
  - effort;
  - **Context**: "Context 61% · 122k of 200k" with a meter bar (`role=meter`, aria values) and a
    title giving the source and age;
  - lines "+412 −96" with the title "Claude Code's count of this session's edits";
  - cost "≈ $14.86" with the label "Claude Code's estimate" (only when shown).

  Every value shows "—" with `usage_missing`'s reason when unknown. Numbers with units are LTR
  islands (`Ltr`), formatted with the locale's number format. Stale values are dimmed, with "as
  of {{age}}" (research U8a).
- **AgentTile**: a thin context meter under the role line, with "61%" text (never colour only).
  When unknown it shows "Context —", with the reason as its title.
- **Rate-limited**: everywhere Rate-limited is shown, "resets {{time}}" appears when
  `rate_limit_resets_at` is set.
- **AppFooter** (wide), and **More** on phones: "5 h 41% · resets 18:47 · Week 12%", with the
  age as a title. Hidden when null.
- **IconNav: Usage** → `#/usage` (all signed-in users; money only per `cost_shown`). On phones
  it is in More.
- **Usage page** (`#/usage`):
  - filters (range segmented control, space, project, member, model, search);
  - three headline cards: cost to date (or lines when cost is hidden), last 7 days vs the 7
    before as ±% ("—" when the earlier week is zero), and cache efficiency of the latest calls;
  - per-day bars (SVG) with a "Show as table" toggle;
  - model breakdown, per project and per member bars (cost or lines, plus conversation
    counts);
  - the conversations table (a list on phones). Each row opens that conversation.
  - "N conversations without usage data".

  Every money figure carries "Claude Code's estimate".
- **ProjectSettings**: a "Show cost" switch (owner), with help text.
