import { createContext, useCallback, useContext, useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import i18next from "i18next";

import { api, ApiError, type AccessMode, type PeerAction, type ServerPeer, type ServerView } from "../api";
import { SettingsFrame } from "../components/SettingsFrame";
import { BackLink } from "../components/BackLink";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { formatCount } from "../components/numbers";
import { relativeAge } from "../components/time";
import { useLive } from "./live";
import {
  ACCESS_MODES,
  ADDRESS_GROUPS,
  blockWarning,
  hostFor,
  hostPort,
  isServerErrorCode,
  LISTEN_CHOICES,
  listenChoice,
  savedAddresses,
  listenOptions,
  parsePort,
  peerFlags,
  peersByRecent,
  PORT_MAX,
  PORT_MIN,
  restartedSince,
  type AddressGroupKind,
  type ListenChoice,
} from "./serverRules";
import { setupErrorText } from "./setupErrors";
import { UPDATES_ANCHOR, UpdatesSection } from "./UpdatesSection";

// Settings → Server settings (015 US3, US4, FR-020 to FR-035; owner only, as the route): how the
// server listens (saved for the next restart, "now" and "after restart" side by side), which
// connections it answers (applies at once), and every peer seen since it started, with what its
// proxy headers claim shown as claims. Every change carries the owner's password, asked once per
// visit and kept only in this page's state. The page shows what the server last answered, with
// when; while it can't be reached it says so and shows nothing as live (Constitution V).

const POLL_MS = 3000;
const RESTART_POLL_MS = 1000;
const RESTART_SLOW_MS = 20000;
const RESET_COMMAND = "rub server reset-network"; // a command: never translated, shown left to right
const SHOW_COMMAND = "rub server show"; // names what is wrong in a settings file it cannot read
const HTTPS_PREFIX = "https://";

/** What the section list names while the server is not read yet: Updates is shown regardless. */
const ONLY_UPDATES = [{ anchor: UPDATES_ANCHOR, title: "updates.title" }] as const;

/** The page's sections, in order, for the section list: a stable anchor and the title's key. */
const SECTIONS = [
  { anchor: "listening", title: "server.listen.title" },
  { anchor: "access", title: "server.access.title" },
  { anchor: "agents", title: "server.agents.title" },
  { anchor: "connections", title: "server.peers.title" },
  { anchor: UPDATES_ANCHOR, title: "updates.title" },
] as const;

type T = (key: string, options?: Record<string, unknown>) => string;

/** A command inside a sentence: left to right in any page direction, never translated. */
const commandIsland = (command: string) => (
  <code className="command-island" dir="ltr">
    <Ltr value={command} />
  </code>
);

/** A refusal of the server routes in the reader's words; the page's own codes first. */
function serverErrorText(t: T, err: unknown): ReactNode {
  if (err instanceof ApiError && isServerErrorCode(err.code)) {
    if (err.code === "bad_port") return t("server.errors.bad_port", { min: formatCount(PORT_MIN, i18next.language), max: formatCount(PORT_MAX, i18next.language) });
    if (err.code === "public_url_invalid") return t("server.errors.public_url_invalid", { prefix: HTTPS_PREFIX });
    // The settings file can't be read: say how it is repaired (contracts/api.md).
    if (err.code === "config_invalid") return withIslands(t("server.errors.config_invalid", { command: slot("command") }), { command: commandIsland(SHOW_COMMAND) });
    return t(`server.errors.${err.code}`);
  }
  return setupErrorText(t, err);
}

const isLockOut = (err: unknown) => err instanceof ApiError && err.code === "would_lock_out";

const isBadPassword = (err: unknown) => err instanceof ApiError && err.code === "bad_password";

interface Ctx {
  view: ServerView;
  password: string;
  /** Runs a change with the password; a wrong password is cleared and asked again at the top. */
  change: <R>(fn: (password: string) => Promise<R>) => Promise<R>;
  /** The server's newest answer, from a change's reply. */
  show: (view: ServerView) => void;
  refresh: () => void;
  restart: () => void;
  restarting: boolean;
  /** Called on any edit: a "the server restarted" notice is done with once the owner moves on. */
  edited: () => void;
}

const ServerCtx = createContext<Ctx | null>(null);
const useServer = () => useContext(ServerCtx) as Ctx;

/** GET /api/v1/server every few seconds while the page is visible; never while it is hidden.
 *  After a restart was asked for (`before`: the start time of the server asked), faster, until a
 *  server with another start time answers. */
function useServerView(before: number | null) {
  const [view, setView] = useState<ServerView | null>(null);
  const [readAt, setReadAt] = useState<number | null>(null);
  const back = restartedSince(before, view);
  const fast = before !== null && !back;
  const [failed, setFailed] = useState<unknown>(null);
  const [asked, setAsked] = useState(0);
  // When the last poll finished, answered or not: the page's clock for "read … ago".
  const [checkedAt, setCheckedAt] = useState<number | null>(null);
  useEffect(() => {
    let live = true;
    let timer: number | undefined;
    const load = () => {
      window.clearTimeout(timer);
      if (document.visibilityState === "hidden") return; // picked up again when visible
      api.server().then(
        (v) => {
          if (!live) return;
          setView(v);
          setReadAt(Date.now());
          setFailed(null);
        },
        (err: unknown) => live && setFailed(err),
      ).finally(() => {
        if (live) setCheckedAt(Date.now());
        if (live) timer = window.setTimeout(load, fast ? RESTART_POLL_MS : POLL_MS);
      });
    };
    load();
    const onVisible = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      live = false;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [fast, asked]);
  const show = useCallback((v: ServerView) => {
    setView(v);
    const at = Date.now();
    setReadAt(at);
    setCheckedAt(at);
    setFailed(null);
  }, []);
  const refresh = useCallback(() => setAsked((n) => n + 1), []);
  return { view, readAt, checkedAt, failed, show, refresh, back };
}

/** A restart asked for: when (for the slow notice), the start time of the server asked, and the
 *  addresses it should come back on. */
type Restart = { since: number; before: number; expect: string[] } | null;

export function ServerSettings() {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [restart, setRestart] = useState<Restart>(null);
  const { view, readAt, checkedAt, failed, show, refresh, back } = useServerView(restart?.before ?? null);
  const waiting = restart !== null && !back;
  // The owner's password: this page's state only, gone when the page is left (FR-035).
  const [password, setPassword] = useState("");
  const [passwordRefused, setPasswordRefused] = useState<ReactNode>(null);
  const [restartFailed, setRestartFailed] = useState<ReactNode>(null);
  const passwordId = `${id}-password`;

  const change = useCallback(
    async <R,>(fn: (pw: string) => Promise<R>): Promise<R> => {
      setPasswordRefused(null);
      try {
        return await fn(password);
      } catch (err) {
        if (isBadPassword(err)) {
          setPassword("");
          setPasswordRefused(serverErrorText(t, err));
          document.getElementById(passwordId)?.focus();
        }
        throw err;
      }
    },
    [password, t, passwordId],
  );

  const doRestart = useCallback(() => {
    if (!view) return;
    const saved = view.listen.saved;
    const expect = Array.isArray(saved.host) ? saved.host.map((a) => hostPort(a, saved.port)) : saved.host === "private" ? [] : [hostPort(saved.host, saved.port)];
    const before = view.started_at;
    setRestartFailed(null);
    change((pw) => api.restartServer(pw)).then(
      () => setRestart({ since: Date.now(), before, expect }),
      (err: unknown) => {
        if (!isBadPassword(err)) setRestartFailed(serverErrorText(t, err));
      },
    );
  }, [view, change, t]);
  const edited = useCallback(() => {
    if (back) setRestart(null);
  }, [back]);

  const age = readAt === null || checkedAt === null ? null : relativeAge(Math.max(0, (checkedAt - readAt) / 1000), i18n.language);
  const slow = waiting && checkedAt !== null && checkedAt - restart.since > RESTART_SLOW_MS;
  const ctx: Ctx | null = view ? { view, password, change, show, refresh, restart: doRestart, restarting: waiting, edited } : null;

  return (
    <SettingsFrame
      titleId="server-title"
      title={t("server.title")}
      lede={t("server.note")}
      back={<BackLink />}
      // Until the server is read only Updates is on the page: the list names only what is there.
      sections={view ? SECTIONS : ONLY_UPDATES}
      className="server-page"
      head={
        <>
          {view === null && !failed && (
            <p className="thread-record-note" role="status">
              {t("board.loading")}
            </p>
          )}
          {view === null && failed !== null && !waiting && (
            <p className="thread-result" role="alert">
              {serverErrorText(t, failed)}
            </p>
          )}
          <div role="status" className="server-live">
            {waiting && <p className="thread-result">{t("server.restart.working")}</p>}
            {back && <p className="thread-result">{t("server.restart.done")}</p>}
          </div>
          {/* The age changes with every poll: shown, not announced each time (only the restart is). */}
          {view !== null && failed !== null && !waiting && age && <p className="thread-result">{t("history.not_refreshed", { age })}</p>}
          {view !== null && failed === null && age && <p className="thread-record-note">{t("server.read_at", { age })}</p>}
          {slow && (
            <div className="notice-block server-warning" role="alert">
              <p>{t("server.restart.slow")}</p>
              {restart.expect.length > 0 && <AddressList addresses={restart.expect} />}
            </div>
          )}
          {restartFailed && (
            <p className="thread-result" role="alert">
              {restartFailed}
            </p>
          )}
        </>
      }
    >
      {view && (
        <div className="field frame-card server-password">
          <label htmlFor={passwordId}>{t("danger.password")}</label>
          <input
            id={passwordId}
            type="password"
            autoComplete="current-password"
            value={password}
            aria-invalid={passwordRefused ? true : undefined}
            aria-describedby={`${id}-password-note${passwordRefused ? ` ${id}-password-error` : ""}`}
            onChange={(e) => setPassword(e.target.value)}
          />
          <span id={`${id}-password-note`} className="field-hint">
            {t("server.password_note")}
          </span>
          {passwordRefused && (
            <span id={`${id}-password-error`} className="field-error" role="alert">
              {passwordRefused}
            </span>
          )}
        </div>
      )}
      {ctx && (
        <ServerCtx.Provider value={ctx}>
          <Listening />
          <Access />
          <Agents />
          <Connections />
        </ServerCtx.Provider>
      )}
      {/* 017: its own reading and its own rights (no password); shown even while the rest loads. */}
      <UpdatesSection />
    </SettingsFrame>
  );
}

function AddressList({ addresses }: { addresses: readonly string[] }) {
  return (
    <ul className="server-addresses">
      {addresses.map((a) => (
        <li key={a} className="path">
          <Ltr value={a} />
        </li>
      ))}
    </ul>
  );
}

function Section({ id, anchor, title, note, children }: { id: string; anchor: string; title: string; note: string; children: ReactNode }) {
  return (
    <section id={anchor} tabIndex={-1} className="settings-section server-section frame-card" aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`} className="wizard-subtitle">
        {title}
      </h2>
      <p className="thread-record-note">{note}</p>
      {children}
    </section>
  );
}

// --- Listening (US4) ---------------------------------------------------------------------------

interface ListenDraft {
  choice: ListenChoice;
  chosen: string[];
  port: string;
}

function Listening() {
  const { t, i18n } = useTranslation();
  const id = useId();
  const { view, password, change, show, restart, restarting, edited } = useServer();
  const { listen } = view;
  const [draft, setDraft] = useState<ListenDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ code: string; text: ReactNode } | null>(null);
  const [lockOut, setLockOut] = useState(false);
  const [saved, setSaved] = useState(false);
  const shown: ListenDraft = draft ?? {
    choice: listenChoice(listen.saved.host),
    chosen: savedAddresses(listen.saved.host),
    port: String(listen.saved.port),
  };
  const edit = (next: Partial<ListenDraft>) => {
    setDraft({ ...shown, ...next });
    setSaved(false);
    setLockOut(false);
    setError(null);
    edited();
  };
  const port = parsePort(shown.port);
  const options = listenOptions(listen.candidates, listen.saved.host);
  const ready = draft !== null && password !== "" && port !== null && !(shown.choice === "chosen" && shown.chosen.length === 0) && !busy && !restarting;

  const save = async (confirm: boolean) => {
    if (port === null) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      show(await change((pw) => api.setServerListen(pw, hostFor(shown.choice, shown.chosen, listen.candidates), port, confirm)));
      setDraft(null);
      setLockOut(false);
      setSaved(true);
    } catch (err) {
      if (isLockOut(err)) setLockOut(true);
      else if (!isBadPassword(err)) setError({ code: err instanceof ApiError ? err.code : "", text: serverErrorText(t, err) });
    } finally {
      setBusy(false);
    }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (ready) void save(false);
  };

  const s = listen.saved;
  const after = Array.isArray(s.host) ? s.host.map((a) => hostPort(a, s.port)) : s.host === "private" ? null : [hostPort(s.host, s.port)];
  const hostError = error && (error.code === "listen_host_not_private" || error.code === "listen_host_must_be_ip");
  const portError = (error && error.code === "bad_port") || (draft !== null && port === null);
  return (
    <Section id={id} anchor="listening" title={t("server.listen.title")} note={t("server.listen.note")}>
      <div className="server-compare">
        <section className="server-compare-side" aria-labelledby={`${id}-now`}>
          <h3 id={`${id}-now`} className="danger-sub">
            {t("server.listen.now")}
          </h3>
          {listen.now.length > 0 ? <AddressList addresses={listen.now} /> : <p className="thread-record-note">{t("server.listen.none")}</p>}
        </section>
        <section className="server-compare-side" aria-labelledby={`${id}-after`}>
          <h3 id={`${id}-after`} className="danger-sub">
            {t("server.listen.after")}
          </h3>
          {after === null ? (
            <p>
              {withIslands(t("server.listen.all_private", { port: slot("port") }), {
                port: (
                  <span className="path">
                    <Ltr value={String(s.port)} />
                  </span>
                ),
              })}
            </p>
          ) : (
            <AddressList addresses={after} />
          )}
        </section>
      </div>
      {listen.missing.length > 0 && (
        <div className="notice-block server-warning" role="status">
          <p>
            <span className="readiness-mark" aria-hidden="true">
              !
            </span>
            {t("server.listen.missing")}
          </p>
          <AddressList addresses={listen.missing} />
        </div>
      )}
      {listen.restart_needed && (
        <div className="notice-block server-notice">
          <p>{t("server.listen.restart_needed")}</p>
          <p className="thread-record-note">{t("server.restart.note")}</p>
          <div className="action-buttons">
            <button type="button" className="button button-primary" disabled={password === "" || restarting} onClick={restart}>
              {restarting ? t("server.restart.working") : t("server.restart.go")}
            </button>
          </div>
        </div>
      )}
      <form className="danger-form" onSubmit={submit}>
        <fieldset className="wizard-roots">
          <legend>{t("server.listen.legend")}</legend>
          {LISTEN_CHOICES.map((c) => (
            <label key={c} className="wizard-root" htmlFor={`${id}-${c}`}>
              <input
                id={`${id}-${c}`}
                type="radio"
                name={`${id}-choice`}
                checked={shown.choice === c}
                aria-invalid={hostError ? true : undefined}
                onChange={() => edit({ choice: c })}
              />
              <span className="server-option">
                <span>{t(`server.listen.choice.${c}`)}</span>
                <span className="field-hint">{t(`server.listen.choice.${c}_hint`)}</span>
              </span>
            </label>
          ))}
        </fieldset>
        {shown.choice === "chosen" && (
          <fieldset className="wizard-roots">
            <legend>{t("server.listen.addresses")}</legend>
            {options.length === 0 && <p className="thread-record-note">{t("server.listen.no_candidates")}</p>}
            {options.map((o, i) => (
              <label key={o.address} className="wizard-root" htmlFor={`${id}-a${i}`}>
                <input
                  id={`${id}-a${i}`}
                  type="checkbox"
                  checked={shown.chosen.includes(o.address)}
                  onChange={(e) => edit({ chosen: e.target.checked ? [...shown.chosen, o.address] : shown.chosen.filter((a) => a !== o.address) })}
                />
                <span className="server-option">
                  <span className="path">
                    <Ltr value={o.address} />
                  </span>
                  {o.iface ? (
                    <span className="field-hint">
                      <Ltr value={o.iface} />
                    </span>
                  ) : (
                    <span className="field-hint">{t("server.listen.not_here")}</span>
                  )}
                </span>
              </label>
            ))}
          </fieldset>
        )}
        <div className="field server-port">
          <label htmlFor={`${id}-port`}>{t("server.listen.port")}</label>
          <input
            id={`${id}-port`}
            type="text"
            inputMode="numeric"
            dir="ltr"
            autoComplete="off"
            value={shown.port}
            aria-invalid={portError ? true : undefined}
            aria-describedby={portError ? `${id}-port-error` : undefined}
            onChange={(e) => edit({ port: e.target.value })}
          />
          {portError && (
            <span id={`${id}-port-error`} className="field-error">
              {t("server.errors.bad_port", { min: formatCount(PORT_MIN, i18n.language), max: formatCount(PORT_MAX, i18n.language) })}
            </span>
          )}
        </div>
        {error && error.code !== "bad_port" && (
          <p className="thread-result" role="alert">
            {error.text}
          </p>
        )}
        {lockOut && (
          <div className="notice-block server-warning" role="alert">
            <p>
              <span className="readiness-mark" aria-hidden="true">
                !
              </span>
              {withIslands(t("server.listen.would_lock_out", { command: slot("command") }), { command: commandIsland(RESET_COMMAND) })}
            </p>
            <div className="action-buttons">
              <button type="button" className="button button-danger" disabled={busy || password === "" || restarting} onClick={() => void save(true)}>
                {t("server.listen.save_anyway")}
              </button>
              <button type="button" className="button" onClick={() => setLockOut(false)}>
                {t("action.cancel")}
              </button>
            </div>
          </div>
        )}
        {!lockOut && (
          <div className="action-buttons">
            <button type="submit" className="button button-primary" disabled={!ready}>
              {t("server.listen.save")}
            </button>
          </div>
        )}
        {saved && (
          <p className="thread-record-note" role="status">
            {t("server.listen.saved")}
          </p>
        )}
      </form>
    </Section>
  );
}

// --- Access (US3) ------------------------------------------------------------------------------

interface AccessDraft {
  mode: AccessMode;
  public_url: string;
  require_https: boolean;
}

function Access() {
  const { t } = useTranslation();
  const id = useId();
  const { view, password, change, show, restarting, edited } = useServer();
  const [draft, setDraft] = useState<AccessDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ code: string; text: ReactNode } | null>(null);
  // Proxied only would refuse this page's own next request: the owner confirms first (as Listening).
  const [lockOut, setLockOut] = useState(false);
  const [saved, setSaved] = useState(false);
  const shown: AccessDraft = draft ?? view.access;
  const edit = (next: Partial<AccessDraft>) => {
    setDraft({ ...shown, ...next });
    setSaved(false);
    setLockOut(false);
    setError(null);
    edited();
  };
  const ready = draft !== null && password !== "" && !busy && !restarting;
  const save = async (confirm: boolean) => {
    setBusy(true);
    setError(null);
    try {
      const body = { mode: shown.mode, public_url: shown.public_url.trim(), require_https: shown.require_https };
      show(await change((pw) => api.setServerAccess(pw, body, confirm)));
      setDraft(null);
      setLockOut(false);
      setSaved(true);
    } catch (err) {
      if (isLockOut(err)) setLockOut(true);
      else if (!isBadPassword(err)) setError({ code: err instanceof ApiError ? err.code : "", text: serverErrorText(t, err) });
    } finally {
      setBusy(false);
    }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (ready) void save(false);
  };
  const urlError = error?.code === "public_url_invalid";
  return (
    <Section id={id} anchor="access" title={t("server.access.title")} note={t("server.access.note")}>
      <form className="danger-form" onSubmit={submit}>
        <fieldset className="wizard-roots">
          <legend>{t("server.access.legend")}</legend>
          {ACCESS_MODES.map((m) => (
            <label key={m} className="wizard-root" htmlFor={`${id}-${m}`}>
              <input id={`${id}-${m}`} type="radio" name={`${id}-mode`} checked={shown.mode === m} onChange={() => edit({ mode: m })} />
              <span className="server-option">
                <span>{t(`server.access.mode.${m}`)}</span>
                <span className="field-hint">{t(`server.access.mode.${m}_hint`)}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <div className="field">
          <label htmlFor={`${id}-url`}>{t("server.access.public_url")}</label>
          <input
            id={`${id}-url`}
            type="text"
            inputMode="url"
            dir="ltr"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            value={shown.public_url}
            aria-invalid={urlError ? true : undefined}
            aria-describedby={`${id}-url-hint${urlError ? ` ${id}-url-error` : ""}`}
            onChange={(e) => edit({ public_url: e.target.value })}
          />
          <span id={`${id}-url-hint`} className="field-hint">
            {t("server.access.public_url_hint", { prefix: HTTPS_PREFIX })}
          </span>
          {urlError && (
            <span id={`${id}-url-error`} className="field-error" role="alert">
              {error.text}
            </span>
          )}
        </div>
        <label className="wizard-root" htmlFor={`${id}-https`}>
          <input id={`${id}-https`} type="checkbox" checked={shown.require_https} onChange={(e) => edit({ require_https: e.target.checked })} />
          <span className="server-option">
            <span>{t("server.access.require_https")}</span>
            <span className="field-hint">{t("server.access.require_https_hint")}</span>
          </span>
        </label>
        {error && !urlError && (
          <p className="thread-result" role="alert">
            {error.text}
          </p>
        )}
        {lockOut ? (
          <div className="notice-block server-warning" role="alert">
            <p>
              <span className="readiness-mark" aria-hidden="true">
                !
              </span>
              {withIslands(t("server.access.would_lock_out", { command: slot("command") }), { command: commandIsland(RESET_COMMAND) })}
            </p>
            <div className="action-buttons">
              <button type="button" className="button button-danger" disabled={busy || password === "" || restarting} onClick={() => void save(true)}>
                {t("server.listen.save_anyway")}
              </button>
              <button type="button" className="button" onClick={() => setLockOut(false)}>
                {t("action.cancel")}
              </button>
            </div>
          </div>
        ) : (
          <div className="action-buttons">
            <button type="submit" className="button button-primary" disabled={!ready}>
              {t("server.access.save")}
            </button>
          </div>
        )}
        {saved && (
          <p className="thread-record-note" role="status">
            {t("settings_project.saved")}
          </p>
        )}
      </form>
    </Section>
  );
}

// --- Bringing in agents: the default for projects that set none ---------------------------------

/** Whether the Lead may bring agents into a conversation without asking: the default for every
 *  project that does not choose its own (a project's, then a conversation's, setting wins). It
 *  only starts agents and never answers their prompts; never worded like a permission mode. */
function Agents() {
  const { t } = useTranslation();
  const id = useId();
  const { view, password, change, show, restarting, edited } = useServer();
  const [draft, setDraft] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ReactNode>(null);
  const [saved, setSaved] = useState(false);
  const current = view.tickets.lead_may_add_agents;
  const shown = draft ?? current;
  const ready = draft !== null && draft !== current && password !== "" && !busy && !restarting;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      show(await change((pw) => api.setServerTickets(pw, shown)));
      setDraft(null);
      setSaved(true);
    } catch (err) {
      if (!isBadPassword(err)) setError(serverErrorText(t, err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Section id={id} anchor="agents" title={t("server.agents.title")} note={t("server.agents.note")}>
      <form className="danger-form" onSubmit={(e) => void submit(e)}>
        <label className="wizard-root" htmlFor={`${id}-lead`}>
          <input
            id={`${id}-lead`}
            type="checkbox"
            checked={shown}
            onChange={(e) => {
              setDraft(e.target.checked);
              setSaved(false);
              setError(null);
              edited();
            }}
          />
          <span className="server-option">
            <span>{t("settings_project.lead_may_add")}</span>
            <span className="field-hint">{t("server.agents.lead_may_add_hint")}</span>
          </span>
        </label>
        {error && (
          <p className="thread-result" role="alert">
            {error}
          </p>
        )}
        <div className="action-buttons">
          <button type="submit" className="button button-primary" disabled={!ready}>
            {t("server.agents.save")}
          </button>
        </div>
        {saved && (
          <p className="thread-record-note" role="status">
            {t("settings_project.saved")}
          </p>
        )}
      </form>
    </Section>
  );
}

// --- Connections (US3) -------------------------------------------------------------------------

/** A peer change (trust, untrust, block, unblock): its reply is the server's newest view.
 *  Trust or stop trusting an address so that the gate would refuse this very request answers
 *  would_lock_out: `lockOut` holds that address and action until the owner confirms (the same
 *  request again with confirm) or cancels. */
function usePeerAction() {
  const { t } = useTranslation();
  const { change, show, edited } = useServer();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ReactNode>(null);
  const [lockOut, setLockOut] = useState<{ peer: string; action: LockOutAction } | null>(null);
  const run = async (peer: string, action: PeerAction, typed = false, confirm = false): Promise<boolean> => {
    setBusy(true);
    setError(null);
    edited();
    try {
      show(await change((pw) => api.serverPeer(pw, peer, action, typed, confirm)));
      setLockOut(null);
      return true;
    } catch (err) {
      if ((action === "trust" || action === "untrust") && isLockOut(err)) setLockOut({ peer, action });
      else if (!isBadPassword(err)) setError(serverErrorText(t, err));
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { run, busy, error, lockOut, cancelLockOut: () => setLockOut(null) };
}

type LockOutAction = "trust" | "untrust";

/** Inline confirm for a trust change that would cut this page off from the server. */
function LockOutConfirm({
  action,
  disabled,
  describedBy,
  onConfirm,
  onCancel,
}: {
  action: LockOutAction;
  disabled: boolean;
  describedBy?: string;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const warning = action === "trust" ? "server.peers.trust_would_lock_out" : "server.peers.untrust_would_lock_out";
  return (
    <div className="notice-block server-warning" role="alert">
      <p>
        <span className="readiness-mark" aria-hidden="true">
          !
        </span>
        {withIslands(t(warning, { command: slot("command") }), { command: commandIsland(RESET_COMMAND) })}
      </p>
      <div className="action-buttons">
        <button type="button" className="button button-danger" disabled={disabled} aria-describedby={describedBy} onClick={onConfirm}>
          {t(action === "trust" ? "server.peers.trust_anyway" : "server.peers.untrust_anyway")}
        </button>
        <button type="button" className="button" onClick={onCancel}>
          {t("action.cancel")}
        </button>
      </div>
    </div>
  );
}

function Connections() {
  const { t, i18n } = useTranslation();
  const id = useId();
  const { view } = useServer();
  const peers = peersByRecent(view.peers);
  return (
    <Section id={id} anchor="connections" title={t("server.peers.title")} note={t("server.peers.note", { max: formatCount(view.peer_limit, i18n.language) })}>
      <You />
      {peers.length === 0 ? (
        <p className="thread-record-note">{t("server.peers.empty")}</p>
      ) : (
        <ul className="server-peers">
          {peers.map((p) => (
            <PeerItem key={p.peer} peer={p} />
          ))}
        </ul>
      )}
      {ADDRESS_GROUPS.map((kind) => (
        <AddressGroup key={kind} kind={kind} />
      ))}
      <TrustTyped />
    </Section>
  );
}

function You() {
  const { t } = useTranslation();
  const id = useId();
  const { you } = useServer().view;
  const how = you.via_proxy ? "server.you.via_proxy" : "server.you.direct";
  return (
    <section className="server-you" aria-labelledby={`${id}-you`}>
      <h3 id={`${id}-you`} className="danger-sub">
        {t("server.you.title")}
      </h3>
      <p>
        {you.peer
          ? withIslands(t(how, { peer: slot("peer") }), {
              peer: (
                <span className="path">
                  <Ltr value={you.peer} />
                </span>
              ),
            })
          : t("display.unknown")}
      </p>
      {you.local && <p className="thread-record-note">{t("server.you.local")}</p>}
    </section>
  );
}

function PeerItem({ peer }: { peer: ServerPeer }) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const { view, password, restarting } = useServer();
  const { serviceNow } = useLive();
  const { run, busy, error, lockOut, cancelLockOut } = usePeerAction();
  const [confirming, setConfirming] = useState<"proxy" | null>(null);
  const flags = peerFlags(peer, view.you);
  const flagged = flags.includes("untrusted_forwarded");
  // The server always refuses blocking this page's own connection, so Block is not offered for it.
  const isSelf = flags.includes("you");
  const now = serviceNow().getTime() / 1000;
  const ago = (s: number) => relativeAge(Math.max(0, now - s), i18n.language) ?? t("display.unknown");
  const off = busy || password === "" || restarting;
  const addrId = `${id}-addr`;
  const notSent = t("server.peers.not_sent");
  const claim = (v: string | null) => (v ? <Ltr value={v} /> : notSent);
  const outcome = t(`server.peers.result.${peer.outcome}`, { defaultValue: t("display.unknown") });
  const block = () => {
    const warn = blockWarning(peer.peer, view);
    if (warn && confirming === null) setConfirming(warn);
    else void run(peer.peer, "block").then(() => setConfirming(null));
  };
  return (
    <li className="server-peer" data-flagged={flagged ? "true" : undefined} aria-labelledby={addrId}>
      <div className="server-peer-head">
        <strong id={addrId} className="path">
          <Ltr value={peer.peer} />
        </strong>
        {flags.length > 0 && (
          <ul className="server-flags">
            {flags.map((f) => (
              <li key={f} className={f === "untrusted_forwarded" || f === "blocked" ? "chip chip-static server-flag-warn" : "chip chip-static"}>
                {f === "untrusted_forwarded" && (
                  <span className="readiness-mark" aria-hidden="true">
                    !
                  </span>
                )}
                {t(`server.peers.flag.${f}`)}
              </li>
            ))}
          </ul>
        )}
      </div>
      <dl className="server-facts">
        <div>
          <dt>{t("server.peers.outcome")}</dt>
          <dd>{outcome}</dd>
        </div>
        <div>
          <dt>{t("server.peers.requests")}</dt>
          <dd>{formatCount(peer.requests, i18n.language)}</dd>
        </div>
        <div>
          <dt>{t("server.peers.refused")}</dt>
          <dd>{formatCount(peer.refused, i18n.language)}</dd>
        </div>
        <div>
          <dt>{t("server.peers.last_seen")}</dt>
          <dd>{ago(peer.last_seen)}</dd>
        </div>
        <div>
          <dt>{t("server.peers.first_seen")}</dt>
          <dd>{ago(peer.first_seen)}</dd>
        </div>
      </dl>
      {peer.forwarded ? (
        <section className="server-claims" aria-labelledby={`${id}-claims`}>
          <h4 id={`${id}-claims`} className="danger-sub">
            {t("server.peers.claims")}
          </h4>
          <dl className="server-facts">
            <div>
              <dt>{t("server.peers.claimed_host")}</dt>
              <dd>{claim(peer.claimed_host)}</dd>
            </div>
            <div>
              <dt>{t("server.peers.claimed_proto")}</dt>
              <dd>{claim(peer.claimed_proto)}</dd>
            </div>
            <div>
              <dt>{t("server.peers.claimed_for")}</dt>
              <dd>{claim(peer.claimed_for)}</dd>
            </div>
          </dl>
        </section>
      ) : (
        <p className="thread-record-note">{t("server.peers.no_headers")}</p>
      )}
      {lockOut?.peer === peer.peer ? (
        <LockOutConfirm
          action={lockOut.action}
          disabled={off}
          describedBy={addrId}
          onConfirm={() => void run(peer.peer, lockOut.action, false, true)}
          onCancel={cancelLockOut}
        />
      ) : confirming ? (
        <div className="notice-block server-warning" role="alert">
          <p>
            <span className="readiness-mark" aria-hidden="true">
              !
            </span>
            {t("server.peers.block_proxy_warning")}
          </p>
          <div className="action-buttons">
            <button type="button" className="button button-danger" disabled={off} aria-describedby={addrId} onClick={block}>
              {t("server.peers.block_anyway")}
            </button>
            <button type="button" className="button" onClick={() => setConfirming(null)}>
              {t("action.cancel")}
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="action-buttons">
            {peer.trusted ? (
              <button type="button" className="button" disabled={off} aria-describedby={addrId} onClick={() => void run(peer.peer, "untrust")}>
                {t("server.peers.untrust")}
              </button>
            ) : (
              <button type="button" className="button" disabled={off || peer.blocked} aria-describedby={addrId} onClick={() => void run(peer.peer, "trust")}>
                {t("server.peers.trust")}
              </button>
            )}
            {peer.blocked ? (
              <button type="button" className="button" disabled={off} aria-describedby={addrId} onClick={() => void run(peer.peer, "unblock")}>
                {t("server.peers.unblock")}
              </button>
            ) : (
              !isSelf && (
                <button type="button" className="button button-danger" disabled={off} aria-describedby={addrId} onClick={block}>
                  {t("server.peers.block")}
                </button>
              )
            )}
          </div>
          {isSelf && !peer.blocked && <p className="thread-record-note">{t("server.peers.block_self_warning")}</p>}
        </>
      )}
      {error && (
        <p className="thread-result" role="alert">
          {error}
        </p>
      )}
    </li>
  );
}

/** The saved lists: trusted proxies (Stop trusting) and blocked addresses (Unblock). */
function AddressGroup({ kind }: { kind: AddressGroupKind }) {
  const { t } = useTranslation();
  const id = useId();
  const { view, password, restarting } = useServer();
  const { run, busy, error, lockOut, cancelLockOut } = usePeerAction();
  const list = kind === "trusted" ? view.trusted_proxies : view.blocked;
  const off = busy || password === "" || restarting;
  const action: PeerAction = kind === "trusted" ? "untrust" : "unblock";
  return (
    <section className="server-group" aria-labelledby={`${id}-title`}>
      <h3 id={`${id}-title`} className="danger-sub">
        {t(`server.${kind}.title`)}
      </h3>
      {list.length === 0 ? (
        <p className="thread-record-note">{t(`server.${kind}.empty`)}</p>
      ) : (
        <ul className="server-list">
          {list.map((a, i) => (
            <li key={a} className="server-list-item">
              <span id={`${id}-${i}`} className="path">
                <Ltr value={a} />
              </span>
              {lockOut?.peer === a ? (
                <LockOutConfirm action={lockOut.action} disabled={off} describedBy={`${id}-${i}`} onConfirm={() => void run(a, lockOut.action, false, true)} onCancel={cancelLockOut} />
              ) : (
                <button type="button" className="button" disabled={off} aria-describedby={`${id}-${i}`} onClick={() => void run(a, action)}>
                  {t(kind === "trusted" ? "server.peers.untrust" : "server.peers.unblock")}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {error && (
        <p className="thread-result" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

/** Trust an address typed by the owner (a proxy that hasn't connected yet). */
function TrustTyped() {
  const { t } = useTranslation();
  const id = useId();
  const { password, restarting } = useServer();
  const { run, busy, error, lockOut, cancelLockOut } = usePeerAction();
  const [typed, setTyped] = useState("");
  const address = typed.trim();
  const ready = address !== "" && password !== "" && !busy && !restarting;
  const trust = (confirm: boolean) => void run(address, "trust", true, confirm).then((ok) => ok && setTyped(""));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (ready) trust(false);
  };
  return (
    <form className="danger-form server-group" onSubmit={submit}>
      <div className="field">
        <label htmlFor={`${id}-addr`}>{t("server.trusted.add")}</label>
        <input
          id={`${id}-addr`}
          type="text"
          inputMode="url"
          dir="ltr"
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          value={typed}
          aria-describedby={`${id}-hint`}
          onChange={(e) => {
            setTyped(e.target.value);
            cancelLockOut();
          }}
        />
        <span id={`${id}-hint`} className="field-hint">
          {t("server.trusted.add_hint")}
        </span>
      </div>
      {error && (
        <p className="thread-result" role="alert">
          {error}
        </p>
      )}
      {lockOut ? (
        <LockOutConfirm action="trust" disabled={!ready} describedBy={`${id}-addr`} onConfirm={() => trust(true)} onCancel={cancelLockOut} />
      ) : (
        <div className="action-buttons">
          <button type="submit" className="button" disabled={!ready}>
            {t("server.trusted.add_go")}
          </button>
        </div>
      )}
    </form>
  );
}
