# Quickstart: validating 008

```bash
scripts/dev.sh demo --composer --terminal --answer   # http://127.0.0.1:8432 · owner / demo-password-123
```

The demo seeds usage samples for harbour members over 14 days, one plan-usage row, `show_cost`
on for harbour and off for atlas, and `billing` Rate-limited with a full 5-hour window.

| # | Width | Steps | Expected |
|---|-------|-------|----------|
| U1 | 1440 | Open `studio` | The status bar shows effort, "Context 61% · 122k of 200k" with a meter, "+412 −96" and "≈ $14.86 Claude Code's estimate" |
| U2 | 1440 | Open an atlas member | No cost. A member without a sample shows "—" and the reason |
| U3 | 1440 | `billing` | "Rate-limited · resets HH:MM" |
| U4 | 1440 | Footer | "5 h 41% · resets … · Week 12%" |
| U5 | 1440 / 390 | `#/usage` | Cards, charts with tables, the list on the phone, "N conversations without usage data". Atlas rows show no money |
| U6 | any | Project settings → Show cost off for harbour | Cost disappears from the status bar and the dashboard |
| U7 | host | `uv run pytest -m host tests/host/test_settings_coexistence.py` | The owner's status-line output is printed unchanged through Rubban's wrapper |
