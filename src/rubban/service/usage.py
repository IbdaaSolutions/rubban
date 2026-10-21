"""Usage figures from Claude Code's status line (008): card fields, the plan windows and the
usage page's sums (research U4-U6, U8a; contracts/service-api.md).

Every figure is Claude Code's own, from the allow-listed reading its status line gave Rubban's
wrapper (U3); nothing here reads a transcript, runs git or reaches the network. A figure Claude
Code did not report is null, never 0, and each carries its source and age (Constitution V).
Cost is Claude Code's estimate at list price, shown only where the project turns it on.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import cast

from rubban.service.state import Card, Lane, Obs
from rubban.store import repo

SOURCE = "statusline"
TURNS_SOURCE = "rubban"  # turns are the Stop observations Rubban saw (spec US5)
PLAN_MAX_AGE = timedelta(hours=6)  # older plan windows are not shown (U6)
STALE_BEHIND = timedelta(seconds=60)  # a sample this far behind the latest hook (U8a)
STALE_WORKING = timedelta(minutes=30)  # a sample this old while Working (U8a)
FULL = 100  # a plan window at this used percentage is what rate-limits (U6)

# launch_record.statusline -> the card's usage_missing when there is no sample (U6).
MISSING: dict[str | None, str] = {
    None: "started_before",
    "too_old": "too_old",
    "owner_off": "owner_off",
    "owner_unsupported": "owner_unsupported",
    "managed": "managed",
    "installed": "not_reported",
}
RANGES: dict[str, int | None] = {"7d": 7, "30d": 30, "all": None}


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _age(at: datetime, now: datetime) -> int:
    return max(0, int((now - at).total_seconds()))


def _iso_epoch(sec: int | None) -> str | None:
    return datetime.fromtimestamp(sec, UTC).isoformat() if sec is not None else None


# --- the card ---------------------------------------------------------------------------------


def card_sample(conn: sqlite3.Connection, launch: repo.Launch) -> repo.UsageSample | None:
    """The newest reading of the card's current Claude session; before that session is known,
    the launch's newest reading."""
    current = repo.current_session(conn, launch.id)
    if current is not None and current[1]:
        return repo.usage_for_session(conn, current[1])
    row = conn.execute(
        "SELECT session_id FROM usage_sample WHERE launch_id = ? ORDER BY at DESC LIMIT 1",
        (launch.id,),
    ).fetchone()
    return repo.usage_for_session(conn, row["session_id"]) if row is not None else None


def stale(sample_at: datetime, card: Card, obs: Iterable[Obs], now: datetime) -> bool:
    """U8a: Claude Code reruns the status line on every update, so a hook newer than the sample
    by over a minute means the line stopped reporting; and a Working session's sample over 30
    minutes old is not believed current."""
    hooks = [o.at for o in obs if o.source.startswith("hook:")]
    if hooks and max(hooks) - sample_at > STALE_BEHIND:
        return True
    return card.lane is Lane.WORKING and now - sample_at > STALE_WORKING


def _full_reset(windows: Iterable[tuple[int | None, int | None]], now: datetime) -> str | None:
    """The later reset of the windows at 100% whose reset is still ahead, else None."""
    ahead = [
        r for pct, r in windows
        if pct is not None and pct >= FULL and r is not None and r > now.timestamp()
    ]  # fmt: skip
    return _iso_epoch(max(ahead)) if ahead else None


def rate_limit_reset(
    sample: repo.UsageSample | None, plan: repo.PlanUsage | None, now: datetime
) -> str | None:
    """When a Rate-limited session can go on (FR-006, U6): from its own newest reading when it
    has plan windows, else from the account's newest reading when at most 6 h old; only a full
    window whose reset is still in the future, the later if both. Never a past time."""
    if sample is not None and (sample.five_pct is not None or sample.week_pct is not None):
        windows = [(sample.five_pct, sample.five_resets_at),
                   (sample.week_pct, sample.week_resets_at)]  # fmt: skip
    elif plan is not None and now - _at(plan.at) <= PLAN_MAX_AGE:
        windows = [(plan.five_pct, plan.five_resets_at), (plan.week_pct, plan.week_resets_at)]
    else:
        return None
    return _full_reset(windows, now)


def rate_limited(card: Card) -> bool:
    """The Rate-limited signal (005 R4): a turn that failed with ``rate_limit``."""
    return card.error and card.reason == "rate_limit"


def card_fields(
    conn: sqlite3.Connection,
    launch: repo.Launch,
    card: Card,
    obs: list[Obs],
    now: datetime,
    *,
    show_cost: bool,
) -> dict[str, object]:
    """The card's 008 fields (data-model "Card fields"). ``usage`` is null with the reason in
    ``usage_missing``; ``cost_usd`` is null unless the project shows cost."""
    sample = card_sample(conn, launch)
    usage: dict[str, object] | None = None
    if sample is not None:
        at = _at(sample.at)
        usage = {
            "at": sample.at, "age_seconds": _age(at, now), "stale": stale(at, card, obs, now),
            "source": SOURCE, "model": sample.model, "effort": sample.effort,
            "context_pct": sample.context_pct, "context_tokens": sample.context_tokens,
            "context_size": sample.context_size, "lines_added": sample.lines_added,
            "lines_removed": sample.lines_removed,
            "cost_usd": sample.cost_usd if show_cost else None,
        }  # fmt: skip
    reset = (
        rate_limit_reset(sample, repo.plan_usage(conn), now) if rate_limited(card) else None
    )  # fmt: skip
    return {
        "usage": usage,
        "usage_missing": None if usage is not None else MISSING[launch.statusline],
        "rate_limit_resets_at": reset,
        "effort": sample.effort if sample is not None else None,
        "cost_shown": show_cost,
    }


def session_reset(conn: sqlite3.Connection, launch: repo.Launch, card: Card) -> str | None:
    """``rate_limit_resets_at`` alone, for summaries (as on the card)."""
    if not rate_limited(card):
        return None
    now = datetime.now(UTC)
    return rate_limit_reset(card_sample(conn, launch), repo.plan_usage(conn), now)


# --- the plan windows -------------------------------------------------------------------------


def plan_json(conn: sqlite3.Connection, now: datetime | None = None) -> dict[str, object] | None:
    """The account's plan windows from the newest reading (US4), or null when there is none
    newer than 6 h. A window Claude Code did not report is null; resets are ISO. Each window
    names its source, as every other reading does (Constitution V)."""
    now = now or datetime.now(UTC)
    plan = repo.plan_usage(conn)
    if plan is None or now - _at(plan.at) > PLAN_MAX_AGE:
        return None

    def window(pct: int | None, resets: int | None) -> dict[str, object] | None:
        if pct is None:
            return None
        return {"pct": pct, "resets_at": _iso_epoch(resets), "source": SOURCE}

    return {
        "five": window(plan.five_pct, plan.five_resets_at),
        "week": window(plan.week_pct, plan.week_resets_at),
        "at": plan.at,
        "age_seconds": _age(_at(plan.at), now),
    }


def plan_signature(plan: Mapping[str, object] | None) -> str:
    """What makes a plan message new (its age alone does not)."""
    if plan is None:
        return "null"
    return repr((plan["five"], plan["week"], plan["at"]))


# --- the usage page (U5) ------------------------------------------------------------------------


def _plus[N: (int, float)](total: N | None, value: N | None) -> N | None:
    """A sum that stays null until some reading reported a value (never $0 or 0 lines for
    none)."""
    if value is None:
        return total
    return value if total is None else total + value


@dataclass
class _Sum:
    # None: no reading here reported it (cost, lines and active time alike; never 0 for none)
    cost: float | None = None
    lines_added: int | None = None
    lines_removed: int | None = None
    active_ms: int | None = None
    conversations: set[str] = field(default_factory=set[str])

    def add(self, row: sqlite3.Row, cost: float | None) -> None:
        self.cost = _plus(self.cost, cost)
        self.lines_added = _plus(self.lines_added, row["lines_added"])
        self.lines_removed = _plus(self.lines_removed, row["lines_removed"])
        self.active_ms = _plus(self.active_ms, row["duration_ms"])
        if row["conversation_id"]:
            self.conversations.add(row["conversation_id"])

    @property
    def lines(self) -> int | None:
        return _plus(self.lines_added, self.lines_removed)


def _money(value: float | None, shown: bool) -> float | None:
    return round(value, 6) if shown and value is not None else None


def _change(now: float | None, before: float | None) -> int | None:
    """The change against the week before, in whole percent; null when that week was zero or
    either week has nothing reported."""
    if now is None or before is None or before == 0:
        return None
    return round((now - before) / before * 100)


@dataclass(frozen=True)
class Scope:
    """What the page asks for: the projects the viewer may read (already filtered by space and
    project), which of them show cost, and the optional member, model and title filters."""

    projects: list[str]
    show_cost: dict[str, bool]
    member: str | None = None
    model: str | None = None
    q: str | None = None


def _local_start(day: date) -> datetime:
    """The instant the host's local ``day`` began."""
    return datetime.combine(day, time()).astimezone()


HEADLINE_DAYS = 14  # the headline compares the last 7 days with the 7 before


def report(
    conn: sqlite3.Connection, scope: Scope, range_: str, today: date | None = None
) -> dict[str, object]:
    """GET /api/v1/usage (contracts/service-api.md): sums of the daily amounts (U5, U9; each row
    already holds what its session added that day, by model). Days are sample-attributed. No
    token totals (U1): the latest context per conversation and the cache share of the latest
    calls instead. A cost Claude Code did not report is null, never 0. ``today`` is the host's
    local date (tests pass one). Every query is batched over the scope, never per conversation:
    the route runs this off the event loop on its own connection."""
    today = today or datetime.now().astimezone().date()
    days_back = RANGES[range_]
    start = today - timedelta(days=days_back - 1) if days_back else None
    last7_from, prev7_from = today - timedelta(days=6), today - timedelta(days=HEADLINE_DAYS - 1)
    # Only the range and the headline's 14 days are read ("all" has no lower bound).
    floor = min(start, prev7_from) if start is not None else None
    rows = repo.usage_daily_rows(conn, scope.projects, since=floor, member=scope.member)
    needle = scope.q.casefold() if scope.q else None

    def wanted(r: sqlite3.Row, *, with_model: bool = True) -> bool:
        if with_model and scope.model is not None and r["model"] != scope.model:
            return False
        return needle is None or (r["title"] is not None and needle in r["title"].casefold())

    picked = [r for r in rows if wanted(r)]
    if start is None:
        start = min((date.fromisoformat(r["day"]) for r in picked), default=None)
    in_range = [r for r in picked if start is not None and date.fromisoformat(r["day"]) >= start]
    # A conversation with readings in range has usage, whatever the model filter (review).
    has_usage = {
        r["conversation_id"] for r in rows
        if r["conversation_id"] and wanted(r, with_model=False)
        and (days_back is None or (start is not None and date.fromisoformat(r["day"]) >= start))
    }  # fmt: skip
    shown = {p for p in scope.projects if scope.show_cost.get(p, False)}
    cost_shown = bool(shown)

    def costed(r: sqlite3.Row) -> float | None:
        return r["cost_usd"] if r["workspace"] in shown else None

    week_cost: dict[str, float | None] = {"last": None, "prev": None}
    week_lines: dict[str, int | None] = {"last": None, "prev": None}
    for r in picked:
        d = date.fromisoformat(r["day"])
        week = (
            "last" if last7_from <= d <= today
            else "prev" if prev7_from <= d < last7_from
            else None
        )  # fmt: skip
        if week:
            week_cost[week] = _plus(week_cost[week], costed(r))
            week_lines[week] = _plus(_plus(week_lines[week], r["lines_added"]), r["lines_removed"])

    by_day: dict[str, _Sum] = defaultdict(_Sum)
    by_model: dict[str, _Sum] = defaultdict(_Sum)
    by_project: dict[str, _Sum] = defaultdict(_Sum)
    by_member: dict[tuple[str, str | None], _Sum] = defaultdict(_Sum)
    by_conv: dict[str, _Sum] = defaultdict(_Sum)
    total = _Sum()
    last_day: dict[str, str] = {}
    conv_rows: dict[str, sqlite3.Row] = {}
    for r in in_range:
        cost = costed(r)
        for agg in (by_day[r["day"]], by_model[r["model"]], by_project[r["workspace"]],
                    by_member[(r["workspace"], r["member"])], total):  # fmt: skip
            agg.add(r, cost)
        if (cid := r["conversation_id"]) is not None:
            by_conv[cid].add(r, cost)
            last_day[cid] = max(last_day.get(cid, ""), r["day"])
            conv_rows[cid] = r

    # The latest calls of the filtered model only: none kept for it is null (review).
    latest = {
        cid: s
        for cid, s in repo.latest_conversation_samples(
            conn, scope.projects, member=scope.member, model=scope.model
        ).items()
        if cid in by_conv
    }  # fmt: skip
    reads = sum(s.cur_cache_read or 0 for s in latest.values())
    calls = sum(
        (s.cur_input or 0) + (s.cur_cache_read or 0) + (s.cur_cache_write or 0)
        for s in latest.values()
    )
    # "all" has no lower bound: its start is only the earliest reading's day.
    since = _local_start(start) if days_back and start is not None else None
    turns = repo.stop_counts(conn, scope.projects, member=scope.member, since=since)
    conversations: list[dict[str, object]] = []
    for cid, total_c in by_conv.items():
        r, s = conv_rows[cid], latest.get(cid)
        if s is not None:
            model: str | None = s.model
        else:  # no reading kept: the day row's model, unless filtered (then null)
            model = (r["model"] or None) if scope.model is None else None
        conversations.append({
            "id": cid, "title": r["title"] or "", "project": r["workspace"],
            "member": r["member"], "model": model,
            "cost": _money(total_c.cost, r["workspace"] in shown),
            "lines_added": total_c.lines_added, "lines_removed": total_c.lines_removed,
            "context_tokens": s.context_tokens if s is not None else None,
            "turns": turns.get(cid, 0), "last_day": last_day[cid],
        })  # fmt: skip
    conversations.sort(
        key=lambda c: (str(c["last_day"]), float(cast(float | None, c["cost"]) or 0)),
        reverse=True,
    )
    last_cost, prev_cost = week_cost["last"], week_cost["prev"]
    last_lines, prev_lines = week_lines["last"], week_lines["prev"]
    return {
        "range": range_,
        "from": start.isoformat() if start is not None else None,
        "to": today.isoformat(),
        "cost_shown": cost_shown,
        "source": SOURCE,
        "turns_source": TURNS_SOURCE,
        "headline": {
            "cost": _money(total.cost, cost_shown),
            "last7": _money(last_cost, cost_shown),
            "prev7": _money(prev_cost, cost_shown),
            "change_pct": _change(last_cost, prev_cost) if cost_shown else None,
            "lines": total.lines,
            "lines_last7": last_lines,
            "lines_prev7": prev_lines,
            "lines_change_pct": _change(last_lines, prev_lines),
            "cache_ratio": round(reads / calls, 4) if calls else None,
        },
        "days": [
            {
                "day": d,
                "cost": _money(s.cost, cost_shown),
                "lines_added": s.lines_added,
                "lines_removed": s.lines_removed,
                "active_ms": s.active_ms,
            }
            for d, s in sorted(by_day.items())
        ],
        "models": [
            {
                "model": m,
                "cost": _money(s.cost, cost_shown),
                "active_ms": s.active_ms,
                "conversations": len(s.conversations),
            }
            for m, s in sorted(by_model.items(), key=lambda kv: -(kv[1].active_ms or 0))
        ],
        "projects": [
            {
                "project": p,
                "cost": _money(s.cost, p in shown),
                "lines_added": s.lines_added,
                "conversations": len(s.conversations),
            }
            for p, s in sorted(by_project.items())
        ],
        "members": [
            {
                "project": p,
                "member": m,
                "cost": _money(s.cost, p in shown),
                "lines_added": s.lines_added,
                "conversations": len(s.conversations),
            }
            for (p, m), s in sorted(by_member.items(), key=lambda kv: (kv[0][0], kv[0][1] or ""))
        ],
        "conversations": conversations,
        "without_usage": _without_usage(conn, scope, since, has_usage, needle),
    }


def _without_usage(
    conn: sqlite3.Connection,
    scope: Scope,
    since: datetime | None,
    has_usage: set[str],
    needle: str | None,
) -> int:
    """Conversations active in range (a launch worked in them since it began) with no reading
    in range. The model filter does not apply: they have none of any model."""
    active = repo.active_conversations(conn, scope.projects, member=scope.member, since=since)
    return sum(
        1
        for cid, title in active
        if cid not in has_usage and (needle is None or needle in (title or "").casefold())
    )
