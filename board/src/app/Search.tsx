import { useEffect, useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, type SearchHit, type SearchQuery } from "../api";
import { Ltr } from "../components/Ltr";
import { errorText, With } from "./ConversationList";
import { fullTime } from "./DateGroups";
import { useLive } from "./live";
import { go, recordHref } from "./router";
import { inFilter, useSpaces } from "./spaceList";
import { SpaceFilter } from "./Spaces";

// Search (002 US4, FR-030, FR-031): conversation titles and Rubban's records across projects,
// filtered by space (US7), project, member (or the lead), dates and author. It says what it covers: titles
// and Rubban's records only, never what was typed in a terminal or the agents' tool activity.
// The query lives in the address, so Back and reload keep it. Excerpts are conversation text:
// shown as written, the matches marked, never reshaped.

const LEAD = "lead:"; // the member filter's value for the lead; member names never hold ":"
const MIN = 2; // the service's shortest query

/** A query as the address carries it, and back. */
export function readQuery(query: string): SearchQuery & { memberChoice: string } {
  const p = new URLSearchParams(query);
  const member = p.get("member") ?? "";
  const lead = p.get("lead") === "1";
  const author = p.get("author");
  return {
    q: p.get("q") ?? "",
    project: p.get("project") ?? "",
    space: p.get("space") ?? "",
    member,
    lead,
    since: p.get("since") ?? "",
    until: p.get("until") ?? "",
    author: author === "me" || author === "agent" ? author : undefined,
    memberChoice: lead ? LEAD : member,
  };
}

/** Day boundaries in the viewer's time zone, as the instants the service compares. */
function dayStart(day: string): string | undefined {
  const [y, m, d] = day.split("-").map(Number);
  return y && m && d ? new Date(y, m - 1, d).toISOString() : undefined;
}
function dayEnd(day: string): string | undefined {
  const [y, m, d] = day.split("-").map(Number);
  return y && m && d ? new Date(new Date(y, m - 1, d + 1).getTime() - 1).toISOString() : undefined;
}

/** The excerpt with its matches marked. Highlights count code points, as the service does. */
export function Excerpt({ text, highlights }: SearchHit["excerpt"]) {
  const points = Array.from(text);
  const out: ReactNode[] = [];
  let at = 0;
  for (const [start, end] of [...highlights].sort((a, b) => a[0] - b[0])) {
    if (start < at || end <= start) continue; // overlapping or empty: never mis-marked
    if (start > at) out.push(points.slice(at, start).join(""));
    out.push(<mark key={start}>{points.slice(start, end).join("")}</mark>);
    at = end;
  }
  if (at < points.length) out.push(points.slice(at).join(""));
  return (
    <span className="search-excerpt" dir="auto">
      {out}
    </span>
  );
}

export function Search({ query }: { query: string }) {
  const { t, i18n } = useTranslation();
  const { projects } = useLive();
  const asked = readQuery(query);
  const [q, setQ] = useState(asked.q);
  const [project, setProject] = useState(asked.project ?? "");
  const [space, setSpace] = useState(asked.space ?? "");
  const spaces = useSpaces();
  const [member, setMember] = useState(asked.memberChoice);
  const [author, setAuthor] = useState<string>(asked.author ?? "");
  const [since, setSince] = useState(asked.since ?? "");
  const [until, setUntil] = useState(asked.until ?? "");
  const [members, setMembers] = useState<string[]>([]);
  // Results belong to the query that asked for them: a newer query never shows older results.
  const [result, setResult] = useState<{ query: string; hits: SearchHit[]; cursor: string | null } | null>(null);
  const [failed, setFailed] = useState<{ query: string; text: string } | null>(null);
  const [paging, setPaging] = useState(false);
  const ids = { q: useId(), space: useId(), project: useId(), member: useId(), author: useId(), since: useId(), until: useId() };
  const searchable = asked.q.trim().length >= MIN;
  const hits = searchable && result?.query === query ? result.hits : null;
  const cursor = hits ? (result?.cursor ?? null) : null;
  const failure = failed?.query === query ? failed.text : null;
  const busy = paging || (searchable && hits === null && failure === null);

  // A member filter only makes sense within one project: its members are read when chosen.
  useEffect(() => {
    if (!project) return;
    api.project(project).then(
      (r) => setMembers(r.members.map((m) => m.name)),
      () => setMembers([]),
    );
  }, [project]);

  const request = (cursorAt: string | null): SearchQuery => ({
    q: asked.q,
    project: asked.project || undefined,
    space: asked.space || undefined,
    member: asked.lead ? undefined : asked.member || undefined,
    lead: asked.lead,
    since: asked.since ? dayStart(asked.since) : undefined,
    until: asked.until ? dayEnd(asked.until) : undefined,
    author: asked.author,
    cursor: cursorAt,
  });

  // The address is the search: run it whenever it changes.
  useEffect(() => {
    if (!searchable) return;
    let stale = false;
    api.search(request(null)).then(
      (r) => {
        if (!stale) setResult({ query, hits: r.hits, cursor: r.next_cursor });
      },
      (err: unknown) => {
        if (!stale) setFailed({ query, text: errorText(t, err) });
      },
    );
    return () => {
      stale = true;
    };
    // request() reads only `asked`, which is `query`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, searchable, t]);

  const more = async () => {
    if (!cursor || !hits) return;
    setPaging(true);
    try {
      const r = await api.search(request(cursor));
      setResult({ query, hits: [...hits, ...r.hits], cursor: r.next_cursor });
    } catch (err) {
      setFailed({ query, text: errorText(t, err) });
    } finally {
      setPaging(false);
    }
  };

  const submit = () => {
    const p = new URLSearchParams({ q: q.trim() });
    if (space) p.set("space", space);
    if (project) p.set("project", project);
    if (project && member === LEAD) p.set("lead", "1");
    else if (project && member) p.set("member", member);
    if (author) p.set("author", author);
    if (since) p.set("since", since);
    if (until) p.set("until", until);
    go({ name: "search", query: p.toString() });
  };

  const tooShort = q.trim().length > 0 && q.trim().length < MIN;

  return (
    <section className="thread search" aria-labelledby="search-title">
      <header className="thread-head">
        <div className="thread-title-block">
          <h1 id="search-title" className="thread-title">
            {t("search.title")}
          </h1>
        </div>
      </header>
      <div className="history-body search-body">
        <form
          className="search-form"
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            if (!tooShort && q.trim()) submit();
          }}
        >
          <div className="search-row">
            <label className="visually-hidden" htmlFor={ids.q}>
              {t("search.label")}
            </label>
            <input
              id={ids.q}
              className="search-input"
              type="search"
              dir="auto"
              value={q}
              placeholder={t("search.placeholder")}
              aria-describedby={`${ids.q}-scope`}
              onChange={(e) => setQ(e.target.value)}
            />
            <button type="submit" className="button button-primary" disabled={tooShort || !q.trim()}>
              {t("search.submit")}
            </button>
          </div>
          {tooShort && <p className="thread-record-note">{t("errors.query_too_short")}</p>}
          <p id={`${ids.q}-scope`} className="thread-record-note search-scope">
            {t("search.scope")}
          </p>
          <div className="search-filters">
            <SpaceFilter
              id={ids.space}
              none={false}
              value={space}
              spaces={spaces}
              onChange={(value) => {
                setSpace(value);
                // A project outside the chosen space would find nothing: the choice is cleared.
                const p = (projects ?? []).find((x) => x.project === project);
                if (p && !inFilter(p, value, spaces)) {
                  setProject("");
                  setMember("");
                  setMembers([]);
                }
              }}
            />
            <label className="field" htmlFor={ids.project}>
              <span>{t("search.project")}</span>
              <select
                id={ids.project}
                className="select"
                value={project}
                onChange={(e) => {
                  setProject(e.target.value);
                  setMember("");
                  setMembers([]);
                }}
              >
                <option value="">{t("search.all_projects")}</option>
                {(projects ?? []).filter((p) => inFilter(p, space, spaces)).map((p) => (
                  <option key={p.project} value={p.project}>
                    {p.project}
                  </option>
                ))}
              </select>
            </label>
            <label className="field" htmlFor={ids.member}>
              <span>{t("search.member")}</span>
              <select
                id={ids.member}
                className="select"
                value={member}
                disabled={!project}
                onChange={(e) => setMember(e.target.value)}
              >
                <option value="">{t("search.anyone")}</option>
                <option value={LEAD}>{t("room.lead")}</option>
                {members.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </label>
            <label className="field" htmlFor={ids.author}>
              <span>{t("search.author")}</span>
              <select id={ids.author} className="select" value={author} onChange={(e) => setAuthor(e.target.value)}>
                <option value="">{t("search.anyone")}</option>
                <option value="me">{t("search.author_me")}</option>
                <option value="agent">{t("search.author_agent")}</option>
              </select>
            </label>
            <label className="field" htmlFor={ids.since}>
              <span>{t("search.since")}</span>
              <input id={ids.since} type="date" value={since} onChange={(e) => setSince(e.target.value)} />
            </label>
            <label className="field" htmlFor={ids.until}>
              <span>{t("search.until")}</span>
              <input id={ids.until} type="date" value={until} onChange={(e) => setUntil(e.target.value)} />
            </label>
          </div>
        </form>
        {failure && (
          <p className="thread-result" role="alert">
            {failure}
          </p>
        )}
        <div role="status" className="search-status">
          {busy ? t("board.loading") : hits !== null && hits.length === 0 ? t("search.none") : ""}
        </div>
        {hits !== null && hits.length > 0 && (
          <ol className="search-results" aria-label={t("search.results")}>
            {hits.map((h, i) => (
              <li key={`${h.conversation}-${h.kind}-${h.created_at}-${i}`}>
                <a className="search-hit" href={recordHref(h.conversation)}>
                  <span className="search-hit-title" dir="auto">
                    {h.title || t("history.untitled")}
                  </span>
                  {h.ref && (
                    <span className="search-hit-ref">
                      <Ltr value={h.ref} />
                    </span>
                  )}
                  <span className="search-hit-meta">
                    <Ltr value={h.project} />
                    <span>
                      <With member={h.member} />
                    </span>
                    <span>
                      {h.kind === "title"
                        ? t("search.in_title")
                        : h.author === "user"
                          ? t("search.from_message")
                          : t("search.from_reply")}
                    </span>
                    <time dateTime={h.created_at}>{fullTime(h.created_at, i18n.language)}</time>
                  </span>
                  <Excerpt text={h.excerpt.text} highlights={h.excerpt.highlights} />
                </a>
              </li>
            ))}
          </ol>
        )}
        {cursor && (
          <p className="history-more">
            <button type="button" className="button" disabled={busy} onClick={() => void more()}>
              {t("search.more")}
            </button>
          </p>
        )}
      </div>
    </section>
  );
}
