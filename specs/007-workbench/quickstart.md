# Quickstart: validating 007

Demo: `scripts/dev.sh demo --composer --terminal --answer`. Every tool is on for harbour and
off for atlas. `studio` replies name `out/promo.png` twice, with different mtimes.

| # | Width | Steps | Expected |
|---|-------|-------|----------|
| K1 | 1440 | studio → Files | `promo.png` "v2 of 2"; v1 "missing" |
| K2 | 1440 | Pin 2 notes on the image, then Send | One message in the thread listing both notes with positions; nothing before the press |
| K3 | 1440 | PRs & CI on a member that is not a GitHub repo | "No GitHub remote" explanation |
| K4 | 1440 | Memory | CLAUDE.md listed with size and age; nothing from the config dir besides memory files |
| K5 | 1440 | Partner | The pane opens a shell in the member folder, labelled "Your shell, not the agent's" |
| K6 | — | (Ask Rubban deferred) | — |
| K7 | any | atlas (tools off) | No tool buttons; a direct request to each route gives 404 |
| K8 | 390 ar | Files and Memory sheets | RTL layout, names as LTR islands, axe AA |
