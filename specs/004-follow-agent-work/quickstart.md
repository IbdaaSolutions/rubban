# Quickstart: validating 004 US3–US5

Demo: `scripts/dev.sh demo --composer --terminal --answer`.

| # | Width | Steps | Expected |
|---|-------|-------|----------|
| F1 | 1440 | Send a message to `studio` | While it works: "Last: Read · 2 tools · 0:03" on the thread, rail and tile. Gone after the reply |
| F2 | 1440 | Read the reply | A heading, a list, `code`, a table and a link render. Raw `<script>` is not shown or run. "Copy" copies the original text |
| F3 | 1440 | A file chip | The PNG opens in the context pane, the `.txt` as a preview. The outside and missing paths stay plain text |
| F4 | 390 | The same on a phone | A full-screen sheet. No horizontal page scroll |
| F5 | 390 ar | An Arabic reply with English code | Paragraphs right-to-left, code left-to-right |
| F6 | any | `curl` the files route with `../`, an absolute path outside, or a link pointing out | 404 with no path in the body (SC-003, automated with 50 cases) |
