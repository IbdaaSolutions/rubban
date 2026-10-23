import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, type UsageQuery, type UsageRange, type UsageReport } from "../api";
import { Cost } from "../components/ContextMeter";
import { Ltr } from "../components/Ltr";
import { countOptions } from "../components/numbers";
import { duration } from "../components/time";
import { changeText, countText, dayText, knownSum, linesText, moneyText, shareText, tokensText } from "../components/usage";
import { errorText, NotRefreshed } from "./ConversationList";
import { useLayout } from "./layout";
import { useLive } from "./live";
import { useLiveRefresh } from "./refresh";
import { go, href } from "./router";
import { inFilter, useSpaces } from "./spaceList";
import { SpaceFilter } from "./Spaces";

// The usage page (008 US5, contracts/board-ui.md): Claude Code's own figures from its status
// line, summed per day, model, project, member and conversation by the service (research U5).
// There are no token totals: Claude Code reports the current context and the latest call only
// (research U1). Money shows only where a project turns cost on, always labelled as Claude Code's
// estimate. Conversations with no reading are counted as such, never as zero (Constitution V).
// Every chart can be read as a table (XII); on phones the conversations table becomes a list.

const RANGES: readonly UsageRange[] = ["7d", "30d", "all"];
const FILTERS = ["space", "project", "member", "model", "q"] as const;

function queryOf(query: string): UsageQuery {
  const p = new URLSearchParams(query);
  const range = p.get("range");
  const out: UsageQuery = { range: RANGES.includes(range as UsageRange) ? (range as UsageRange) : "30d" };
  for (const k of FILTERS) {
    const v = p.get(k);
    if (v) out[k] = v;
  }
  return out;
}

function addressOf(q: UsageQuery): string {
  const p = new URLSearchParams({ range: q.range });
  for (const k of FILTERS) {
    const v = q[k];
    if (v) p.set(k, v);
  }
  return p.toString();
}

export function Usage({ query }: { query: string }) {
  const { t } = useTranslation();
  const { online } = useLive();
  const filters = queryOf(query);
  const key = addressOf(filters);
  const [report, setReport] = useState<{ key: string; data: UsageReport } | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const [refreshFailed, setRefreshFailed] = useState(false);
  const latest = useRef(key);
  // Every member and model seen in this visit, so a narrowed answer never empties its own choices.
  const [seen, setSeen] = useState<{ members: Map<string, string[]>; models: Set<string> }>(() => ({ members: new Map(), models: new Set() }));

  const load = useCallback(() => {
    const asked = key;
    latest.current = asked;
    api.usage(queryOf(asked)).then(
      (data) => {
        if (latest.current !== asked) return;
        setReport({ key: asked, data });
        setFailed(null);
        setRefreshFailed(false);
        setLoadedAt(new Date());
        setSeen((old) => {
          const members = new Map(old.members);
          for (const m of data.members) {
            if (m.member === null) continue;
            const projects = members.get(m.member) ?? [];
            if (!projects.includes(m.project)) members.set(m.member, [...projects, m.project]);
          }
          const models = new Set(old.models);
          for (const m of data.models) if (m.model) models.add(m.model);
          return { members, models };
        });
      },
      (err: unknown) => {
        if (latest.current !== asked) return;
        setFailed(errorText(t, err));
        setRefreshFailed(true);
      },
    );
  }, [key, t]);

  useEffect(() => {
    load();
  }, [load]);
  useLiveRefresh(load, 10_000);

  const set = useCallback((change: Partial<UsageQuery>) => go({ name: "usage", query: addressOf({ ...queryOf(key), ...change }) }, true), [key]);
  const data = report?.data ?? null;
  const current = report?.key === key;

  return (
    <section className="thread usage" aria-labelledby="usage-title">
      <header className="thread-head">
        <div className="thread-title-block">
          <h1 id="usage-title" className="thread-title">
            {t("usage.title")}
          </h1>
          <p className="thread-sub">{t("usage.subtitle")}</p>
        </div>
      </header>
      <div className="history-body usage-body">
        <Filters filters={filters} set={set} seen={seen} />
        {data !== null && (refreshFailed || !online) && <NotRefreshed since={loadedAt} />}
        {failed && (
          <p className="thread-result" role="alert">
            {failed}
          </p>
        )}
        <div role="status" className="search-status">
          {!current && !failed ? t("board.loading") : ""}
        </div>
        {data !== null && <Report data={data} />}
      </div>
    </section>
  );
}

function Filters({
  filters,
  set,
  seen,
}: {
  filters: UsageQuery;
  set: (change: Partial<UsageQuery>) => void;
  seen: { members: Map<string, string[]>; models: Set<string> };
}) {
  const { t, i18n } = useTranslation();
  const { projects } = useLive();
  const spaces = useSpaces();
  const ids = { range: useId(), space: useId(), project: useId(), member: useId(), model: useId(), q: useId() };
  // The search follows typing after a pause; the address keeps it (Back and reload). When the
  // address changes by other means (Back, a link to /-/usage), the box follows it; typing in
  // progress is told apart by `synced`, the address the box last saw.
  const asked = filters.q ?? "";
  const [box, setBox] = useState({ q: asked, synced: asked });
  let q = box.q;
  if (box.synced !== asked) {
    // Our own debounce wrote the box's text: keep it as typed. Anything else: take the address.
    q = box.q.trim() === asked ? box.q : asked;
    setBox({ q, synced: asked });
  }
  const setQ = (value: string) => setBox({ q: value, synced: asked });
  useEffect(() => {
    if (q.trim() === asked) return;
    const timer = window.setTimeout(() => set({ q: q.trim() || undefined }), 400);
    return () => window.clearTimeout(timer);
  }, [q, asked, set]);

  const shownProjects = (projects ?? []).filter((p) => inFilter(p, filters.space ?? "", spaces));
  const members = [...seen.members.entries()]
    .filter(([, ps]) => !filters.project || ps.includes(filters.project))
    .map(([m]) => m);
  if (filters.member && !members.includes(filters.member)) members.push(filters.member);
  const models = [...seen.models];
  if (filters.model && !models.includes(filters.model)) models.push(filters.model);
  // Names and models in the reader's own order (their locale's collation), never code-point order.
  const collator = new Intl.Collator(i18n.language);
  members.sort(collator.compare);
  models.sort(collator.compare);

  return (
    <form
      className="usage-filters"
      role="search"
      aria-label={t("usage.filters")}
      onSubmit={(e) => {
        e.preventDefault();
        set({ q: q.trim() || undefined });
      }}
    >
      <fieldset className="segmented usage-range">
        <legend>{t("usage.range.label")}</legend>
        {RANGES.map((r) => (
          <label key={r} className="segment">
            <input type="radio" name={ids.range} value={r} checked={filters.range === r} onChange={() => set({ range: r })} />
            <span>{t(`usage.range.${r}`)}</span>
          </label>
        ))}
      </fieldset>
      <SpaceFilter
        id={ids.space}
        none={false}
        value={filters.space ?? ""}
        spaces={spaces}
        onChange={(value) => {
          const p = (projects ?? []).find((x) => x.project === filters.project);
          const keep = p ? inFilter(p, value, spaces) : true;
          set({ space: value || undefined, ...(keep ? {} : { project: undefined, member: undefined }) });
        }}
      />
      <label className="field" htmlFor={ids.project}>
        <span>{t("search.project")}</span>
        <select
          id={ids.project}
          className="select"
          value={filters.project ?? ""}
          onChange={(e) => set({ project: e.target.value || undefined, member: undefined })}
        >
          <option value="">{t("search.all_projects")}</option>
          {shownProjects.map((p) => (
            <option key={p.project} value={p.project}>
              {p.project}
            </option>
          ))}
        </select>
      </label>
      <label className="field" htmlFor={ids.member}>
        <span>{t("search.member")}</span>
        <select id={ids.member} className="select" value={filters.member ?? ""} onChange={(e) => set({ member: e.target.value || undefined })}>
          <option value="">{t("search.anyone")}</option>
          {members.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </select>
      </label>
      <label className="field" htmlFor={ids.model}>
        <span>{t("statusbar.model")}</span>
        <select id={ids.model} className="select" value={filters.model ?? ""} onChange={(e) => set({ model: e.target.value || undefined })}>
          <option value="">{t("usage.all_models")}</option>
          {models.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </select>
      </label>
      <label className="field usage-q" htmlFor={ids.q}>
        <span>{t("usage.search")}</span>
        <input
          id={ids.q}
          className="search-input"
          type="search"
          dir="auto"
          value={q}
          placeholder={t("usage.search_placeholder")}
          onChange={(e) => setQ(e.target.value)}
        />
      </label>
    </form>
  );
}

/** Lines added and removed, each signed, each an LTR island ("+412 −96"), with its words for
 * assistive tech; "—" when Claude Code never reported them (never 0). */
function Lines({ added, removed }: { added: number | null; removed: number | null }) {
  const { t, i18n } = useTranslation();
  if (added === null || removed === null) return <>{t("context.unknown")}</>;
  const l = linesText(added, removed, i18n.language);
  return (
    <span className="usage-lines">
      <span aria-hidden="true">
        <Ltr value={l.added} /> <Ltr value={l.removed} />
      </span>
      <span className="visually-hidden">
        {t("usage.lines_sr", { added: countText(added, i18n.language), removed: countText(removed, i18n.language) })}
      </span>
    </span>
  );
}

/** "≈ $3.12", the amount an LTR island; null (not shown, or not reported) is "—". */
function Money({ usd }: { usd: number | null }) {
  return (
    <span className="usage-amount">
      <Cost usd={usd} />
    </span>
  );
}

/** A count as an LTR island, or "—" when it was never reported (never 0). */
function Count({ n }: { n: number | null }) {
  const { t, i18n } = useTranslation();
  return n === null ? <>{t("context.unknown")}</> : <Ltr value={countText(n, i18n.language)} />;
}

/** Active time, or "—" when Claude Code never reported it (never 0). */
function Active({ ms }: { ms: number | null }) {
  const { t, i18n } = useTranslation();
  return <>{ms === null ? t("context.unknown") : duration(ms / 1000, i18n.language)}</>;
}

export function Report({ data }: { data: UsageReport }) {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const empty = data.days.length === 0 && data.conversations.length === 0;
  const added = knownSum(data.days.map((d) => d.lines_added));
  const removed = knownSum(data.days.map((d) => d.lines_removed));
  const h = data.headline;
  // Without cost, the headline is the lines Claude Code counted (added plus removed).
  const change = changeText(data.cost_shown ? h.change_pct : h.lines_change_pct, locale);
  // With cost on, a week with no reported cost (null, unlike a reported 0) leaves no change figure.
  const unreported = data.cost_shown && (h.last7 === null || h.prev7 === null);
  return (
    <>
      {empty && <p className="empty">{t("usage.empty")}</p>}
      {!empty && (
        <div className="usage-cards">
          {data.cost_shown ? (
            <Headline label={t("usage.headline.cost")} note={t("usage.estimate")}>
              <Money usd={h.cost} />
              <span className="usage-card-sub">{t("usage.conversation_count", countOptions(data.conversations.length, locale))}</span>
            </Headline>
          ) : (
            <Headline label={t("usage.headline.lines")} note={t("usage.lines_hint")}>
              <Count n={h.lines} />
              <span className="usage-card-sub">
                <Lines added={added} removed={removed} />
              </span>
              <span className="usage-card-sub">{t("usage.conversation_count", countOptions(data.conversations.length, locale))}</span>
            </Headline>
          )}
          <Headline
            label={t(data.cost_shown ? "usage.headline.last7" : "usage.headline.last7_lines")}
            note={data.cost_shown ? t("usage.estimate") : null}
          >
            {data.cost_shown ? (
              <Money usd={h.last7} />
            ) : (
              <Count n={h.lines_last7} />
            )}
            <span className="usage-card-sub">
              {change
                ? t("usage.headline.change", { pct: change })
                : t(unreported ? "usage.headline.change_unreported" : "usage.headline.change_none")}
            </span>
          </Headline>
          <Headline label={t("usage.headline.cache")} note={null}>
            <span>{h.cache_ratio === null ? t("context.unknown") : <Ltr value={shareText(h.cache_ratio, locale)} />}</span>
            <span className="usage-card-sub">{t(h.cache_ratio === null ? "usage.headline.cache_none" : "usage.headline.cache_sub")}</span>
          </Headline>
        </div>
      )}
      {!empty && (
        <div className="usage-grid">
          <DayChart data={data} />
          <Breakdowns data={data} />
        </div>
      )}
      {data.conversations.length > 0 && <Conversations data={data} />}
      {data.without_usage > 0 && (
        <p className="usage-without" role="note">
          {t("usage.without", countOptions(data.without_usage, locale))}
        </p>
      )}
      <p className="thread-record-note usage-foot">{t("usage.footnote")}</p>
    </>
  );
}

function Headline({ label, note, children }: { label: string; note: string | null; children: ReactNode }) {
  return (
    <section className="usage-card">
      <h2 className="usage-card-label">{label}</h2>
      <p className="usage-card-value">{children}</p>
      {note && <p className="usage-card-note">{note}</p>}
    </section>
  );
}

/** A chart with its numbers as a table on request (XII: never a picture alone). */
function ChartCard({
  title,
  note,
  chart,
  table,
  wide = false,
  extra,
}: {
  title: string;
  note: string | null;
  chart: ReactNode;
  table: ReactNode;
  wide?: boolean;
  extra?: ReactNode;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [asTable, setAsTable] = useState(false);
  return (
    <section className={`usage-chart${wide ? " is-wide" : ""}`} aria-labelledby={`${id}-h`}>
      <header className="usage-chart-head">
        <h2 id={`${id}-h`} className="usage-chart-title">
          {title}
        </h2>
        <button type="button" className="button button-quiet usage-toggle" aria-pressed={asTable} onClick={() => setAsTable((v) => !v)}>
          {t("usage.show_table")}
        </button>
      </header>
      {note && <p className="usage-card-note">{note}</p>}
      {extra}
      {asTable ? <div className="usage-table-wrap">{table}</div> : chart}
    </section>
  );
}

type DayMetric = "cost" | "lines" | "active";

function DayChart({ data }: { data: UsageReport }) {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const id = useId();
  const metrics: DayMetric[] = data.cost_shown ? ["cost", "lines", "active"] : ["lines", "active"];
  const [chosen, setMetric] = useState<DayMetric>(metrics[0] ?? "lines");
  const metric = metrics.includes(chosen) ? chosen : (metrics[0] ?? "lines");
  // A day with no reported cost, lines or active time has no value (null), drawn as no bar and
  // read as "—", never 0.
  const valueOf = (d: UsageReport["days"][number]): number | null =>
    metric === "cost" ? d.cost : metric === "lines" ? knownSum([d.lines_added, d.lines_removed]) : d.active_ms;
  const textOf = (v: number | null) =>
    v === null
      ? t("context.unknown")
      : metric === "cost"
      ? t("usage.cost_value", { amount: moneyText(v, locale) })
      : metric === "lines"
        ? countText(v, locale)
        : duration(v / 1000, locale);
  const days = data.days;
  const values = days.map(valueOf);
  // No day reported a value (every cost null): the highest is unknown, not $0.
  const max = values.some((v) => v !== null) ? Math.max(0, ...values.map((v) => v ?? 0)) : null;
  const W = 10;
  const title = t(`usage.day.${metric}`);
  const chart =
    days.length === 0 ? (
      <p className="empty">{t("usage.empty")}</p>
    ) : (
      <figure className="usage-bars">
        <p className="usage-axis-max">{t("usage.chart.max", { value: textOf(max) })}</p>
        <svg
          className="usage-svg"
          viewBox={`0 0 ${days.length * W} 100`}
          preserveAspectRatio="none"
          role="img"
          aria-label={t("usage.chart.summary", {
            title,
            from: dayText(days[0]?.day ?? "", locale),
            to: dayText(days.at(-1)?.day ?? "", locale),
            max: textOf(max),
          })}
        >
          <line x1={0} x2={days.length * W} y1={100} y2={100} className="usage-svg-base" />
          {days.map((d, i) => {
            const v = valueOf(d);
            const n = v ?? 0;
            const hgt = max !== null && max > 0 ? Math.max(n > 0 ? 1.5 : 0, (n / max) * 100) : 0;
            return (
              <rect key={d.day} x={i * W + 1.5} width={W - 3} y={100 - hgt} height={hgt} className="usage-svg-bar">
                <title>{t("usage.chart.bar", { day: dayText(d.day, locale), value: textOf(v) })}</title>
              </rect>
            );
          })}
        </svg>
        <figcaption className="usage-axis">
          <span>{dayText(days[0]?.day ?? "", locale)}</span>
          {days.length > 1 && <span>{dayText(days.at(-1)?.day ?? "", locale)}</span>}
        </figcaption>
      </figure>
    );
  const table = (
    <table className="table usage-table">
      <caption className="visually-hidden">{t("usage.day.table")}</caption>
      <thead>
        <tr>
          <th scope="col">{t("usage.col.day")}</th>
          {data.cost_shown && <th scope="col">{t("usage.col.cost")}</th>}
          <th scope="col">{t("usage.col.lines")}</th>
          <th scope="col">{t("usage.col.active")}</th>
        </tr>
      </thead>
      <tbody>
        {days.map((d) => (
          <tr key={d.day}>
            <th scope="row">{dayText(d.day, locale)}</th>
            {data.cost_shown && (
              <td>
                <Money usd={d.cost} />
              </td>
            )}
            <td>
              <Lines added={d.lines_added} removed={d.lines_removed} />
            </td>
            <td>
              <Active ms={d.active_ms} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
  const picker =
    metrics.length > 1 ? (
      <fieldset className="segmented usage-metric">
        <legend className="visually-hidden">{t("usage.day.show")}</legend>
        {metrics.map((m) => (
          <label key={m} className="segment">
            <input type="radio" name={id} value={m} checked={metric === m} onChange={() => setMetric(m)} />
            <span>{t(`usage.day.pick.${m}`)}</span>
          </label>
        ))}
      </fieldset>
    ) : null;
  return (
    <ChartCard
      wide
      title={title}
      note={metric === "cost" ? t("usage.estimate") : t("usage.by_day_note")}
      extra={picker}
      chart={chart}
      table={table}
    />
  );
}

interface BarRow {
  key: string;
  name: ReactNode;
  value: number;
  shown: ReactNode;
  conversations: number;
}

function BarList({ rows, label }: { rows: BarRow[]; label: string }) {
  const { t, i18n } = useTranslation();
  const max = Math.max(0, ...rows.map((r) => r.value));
  if (rows.length === 0) return <p className="empty">{t("usage.empty")}</p>;
  return (
    <ul className="usage-barlist" aria-label={label}>
      {rows.map((r) => (
        <li key={r.key}>
          <span className="usage-bar-top">
            <strong>{r.name}</strong>
            <span>
              {r.shown}
              <span className="usage-bar-count">{t("usage.conversation_count", countOptions(r.conversations, i18n.language))}</span>
            </span>
          </span>
          <span className="usage-bar-track" aria-hidden="true">
            <span className="usage-bar-fill" style={{ inlineSize: `${max > 0 ? (r.value / max) * 100 : 0}%` }} />
          </span>
        </li>
      ))}
    </ul>
  );
}

function BarTable({ rows, first, valueHead }: { rows: BarRow[]; first: string; valueHead: string }) {
  const { t, i18n } = useTranslation();
  return (
    <table className="table usage-table">
      <thead>
        <tr>
          <th scope="col">{first}</th>
          <th scope="col">{valueHead}</th>
          <th scope="col">{t("usage.col.conversations")}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.key}>
            <th scope="row">{r.name}</th>
            <td>{r.shown}</td>
            <td>{countText(r.conversations, i18n.language)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Breakdowns({ data }: { data: UsageReport }) {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const money = data.cost_shown;
  // Null: not reported, or the project doesn't show cost; the report doesn't say which.
  const hidden = t("usage.cost_none");
  const costOrLines = (cost: number | null, lines: number | null): { value: number; shown: ReactNode } =>
    money
      ? {
          value: cost ?? 0,
          shown: cost === null ? <span title={hidden}>{t("context.unknown")}<span className="visually-hidden">{hidden}</span></span> : <Money usd={cost} />,
        }
      : { value: lines ?? 0, shown: lines === null ? t("context.unknown") : <Ltr value={linesText(lines, 0, locale).added} /> };
  const models: BarRow[] = data.models.map((m) => ({
    key: m.model,
    name: m.model ? <Ltr value={m.model} /> : t("usage.model_unknown"),
    conversations: m.conversations,
    ...(money ? costOrLines(m.cost, 0) : { value: m.active_ms ?? 0, shown: <Active ms={m.active_ms} /> }),
  }));
  const projects: BarRow[] = data.projects.map((p) => ({
    key: p.project,
    name: <Ltr value={p.project} />,
    conversations: p.conversations,
    ...costOrLines(p.cost, p.lines_added),
  }));
  const many = new Set(data.members.map((m) => m.project)).size > 1;
  const members: BarRow[] = data.members.map((m) => ({
    key: `${m.project}\u0000${m.member ?? ""}`,
    name: (
      <>
        {m.member === null ? t("room.lead") : <Ltr value={m.member} />}
        {many && (
          <span className="usage-bar-project">
            <Ltr value={m.project} />
          </span>
        )}
      </>
    ),
    conversations: m.conversations,
    ...costOrLines(m.cost, m.lines_added),
  }));
  const note = money ? t("usage.estimate") : t("usage.lines_added_note");
  const valueHead = money ? t("usage.col.cost") : t("usage.col.lines_added");
  return (
    <>
      <ChartCard
        title={t("usage.by_model")}
        note={money ? t("usage.estimate") : t("usage.by_model_active")}
        chart={<BarList rows={models} label={t("usage.by_model")} />}
        table={<BarTable rows={models} first={t("statusbar.model")} valueHead={money ? valueHead : t("usage.col.active")} />}
      />
      <ChartCard
        title={t("usage.by_project")}
        note={note}
        chart={<BarList rows={projects} label={t("usage.by_project")} />}
        table={<BarTable rows={projects} first={t("search.project")} valueHead={valueHead} />}
      />
      <ChartCard
        title={t("usage.by_member")}
        note={note}
        chart={<BarList rows={members} label={t("usage.by_member")} />}
        table={<BarTable rows={members} first={t("search.member")} valueHead={valueHead} />}
      />
    </>
  );
}

function Conversations({ data }: { data: UsageReport }) {
  const { t, i18n } = useTranslation();
  const layout = useLayout();
  const locale = i18n.language;
  const id = useId();
  const dash = t("context.unknown");
  const open = (c: string) => go({ name: "conversation", id: c });
  const linesOf = (c: UsageReport["conversations"][number]) => <Lines added={c.lines_added} removed={c.lines_removed} />;
  const ctxOf = (c: UsageReport["conversations"][number]) =>
    c.context_tokens === null ? dash : <Ltr value={tokensText(c.context_tokens, locale)} />;
  const memberOf = (c: UsageReport["conversations"][number]) => (c.member === null ? t("room.lead") : <Ltr value={c.member} />);
  const dayOf = (c: UsageReport["conversations"][number]) => (c.last_day ? dayText(c.last_day, locale) : dash);
  const turnsOf = (c: UsageReport["conversations"][number]) => (c.turns === null ? dash : countText(c.turns, locale));
  return (
    <section className="usage-convs" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="usage-chart-title">
        {t("usage.conversations")}
      </h2>
      {data.cost_shown && <p className="usage-card-note">{t("usage.estimate")}</p>}
      {layout === "phone" ? (
        <ul className="usage-conv-list">
          {data.conversations.map((c) => (
            <li key={c.id}>
              <a className="usage-conv" href={href({ name: "conversation", id: c.id })}>
                <span className="usage-conv-title" dir="auto">
                  {c.title || t("history.untitled")}
                </span>
                <span className="usage-conv-meta">
                  <Ltr value={c.project} />
                  <span>{memberOf(c)}</span>
                  {c.model && <Ltr value={c.model} />}
                </span>
                <dl className="usage-conv-facts">
                  {data.cost_shown && (
                    <div>
                      <dt>{t("usage.col.cost")}</dt>
                      <dd>
                        <Money usd={c.cost} />
                      </dd>
                    </div>
                  )}
                  <div>
                    <dt>{t("usage.col.lines")}</dt>
                    <dd>{linesOf(c)}</dd>
                  </div>
                  <div>
                    <dt>{t("usage.col.context")}</dt>
                    <dd>{ctxOf(c)}</dd>
                  </div>
                  <div>
                    <dt>{t("usage.col.turns")}</dt>
                    <dd>{turnsOf(c)}</dd>
                  </div>
                  <div>
                    <dt>{t("usage.col.day")}</dt>
                    <dd>{dayOf(c)}</dd>
                  </div>
                </dl>
              </a>
            </li>
          ))}
        </ul>
      ) : (
        <div className="usage-table-wrap">
          <table className="table usage-table usage-conv-table">
            <thead>
              <tr>
                <th scope="col">{t("usage.col.title")}</th>
                <th scope="col">{t("search.project")}</th>
                <th scope="col">{t("search.member")}</th>
                <th scope="col">{t("statusbar.model")}</th>
                {data.cost_shown && <th scope="col">{t("usage.col.cost")}</th>}
                <th scope="col">{t("usage.col.lines")}</th>
                <th scope="col">{t("usage.col.context")}</th>
                <th scope="col">{t("usage.col.turns")}</th>
                <th scope="col">{t("usage.col.day")}</th>
              </tr>
            </thead>
            <tbody>
              {data.conversations.map((c) => (
                <tr
                  key={c.id}
                  className="usage-row"
                  // The whole row opens it; a press on its own link is that link's (one navigation).
                  onClick={(e) => {
                    if (!(e.target instanceof Element && e.target.closest("a"))) open(c.id);
                  }}
                >
                  <th scope="row">
                    <a href={href({ name: "conversation", id: c.id })} dir="auto">
                      {c.title || t("history.untitled")}
                    </a>
                  </th>
                  <td>
                    <Ltr value={c.project} />
                  </td>
                  <td>{memberOf(c)}</td>
                  <td>{c.model ? <Ltr value={c.model} /> : dash}</td>
                  {data.cost_shown && (
                    <td>
                      <Money usd={c.cost} />
                    </td>
                  )}
                  <td>{linesOf(c)}</td>
                  <td>{ctxOf(c)}</td>
                  <td>{turnsOf(c)}</td>
                  <td>{dayOf(c)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
