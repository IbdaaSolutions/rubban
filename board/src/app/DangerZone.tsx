import { useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import i18next from "i18next";

import { api, ApiError } from "../api";
import { BackLink } from "../components/BackLink";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { countOptions } from "../components/numbers";
import { purgeLines, typedMatches } from "./dangerRules";
import { useLive } from "./live";
import { announceReset, RESET_UNDER_WAY } from "./ResetScreen";
import { setupErrorText } from "./setupErrors";

// Settings → Danger zone (012 US8, FR-031 to FR-034; owner only, as the route): Delete removed
// records now, and Reset Rubban. Each says what it deletes and what it keeps, and goes ahead only
// with the owner's password and the word the page asks for (the catalogue's, in the reader's
// language; the service checks both again). A wrong password or word deletes nothing. A reset
// hands over to the reset page (ResetScreen.tsx), which follows what the service says.

type Action = "purge" | "reset";
const COMMAND = "rub up"; // a command: never translated, shown left to right

export function DangerZone() {
  const { t } = useTranslation();
  const { reset } = useLive();
  // A reset cut short, as the service found it at its last start (R11): said here, where resets are.
  const after = reset?.phase && !RESET_UNDER_WAY.has(reset.phase) ? reset.phase : null;
  return (
    <section className="page" aria-labelledby="danger-title">
      <BackLink />
      <div className="panel panel-wide danger-page">
        <h1 id="danger-title">{t("danger.title")}</h1>
        <p>{t("danger.note")}</p>
        {after && (
          <p className="thread-result" role="status">
            {t(`reset_state.after_start.${after}`, { defaultValue: t("display.unknown") })}
          </p>
        )}
        <DangerAction action="purge" />
        <DangerAction action="reset" />
      </div>
    </section>
  );
}

function refusalText(t: (key: string, options?: Record<string, unknown>) => string, err: unknown): string {
  if (err instanceof ApiError && err.code === "reset_blocked") {
    const sessions = Array.isArray(err.params.sessions) ? err.params.sessions.filter((s): s is string => typeof s === "string") : [];
    // No session named: Rubban could not tell which sessions run (tmux did not answer).
    if (sessions.length === 0) return t("errors.reset_blocked_unknown");
    return t("errors.reset_blocked", { ...countOptions(sessions.length, i18next.language), sessions: new Intl.ListFormat(i18next.language, { type: "conjunction" }).format(sessions) });
  }
  return setupErrorText(t, err);
}

function DangerAction({ action }: { action: Action }) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [password, setPassword] = useState("");
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const [deleted, setDeleted] = useState<{ kind: string; count: number }[] | null>(null);
  const word = t("danger.confirm_word");
  const ready = password !== "" && typedMatches(typed, word) && !busy;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!ready) return;
    setBusy(true);
    setRefused(null);
    setDeleted(null);
    try {
      if (action === "purge") {
        const r = await api.purgeRemoved(password, typed.normalize("NFC").trim(), i18n.language);
        setDeleted(purgeLines(r.deleted ?? {}));
        setTyped("");
      } else {
        const r = await api.resetRubban(password, typed.normalize("NFC").trim(), i18n.language);
        announceReset(r.phase ?? null);
      }
    } catch (err) {
      setRefused(refusalText(t, err));
    } finally {
      setPassword(""); // never kept past one try
      setBusy(false);
    }
  };

  const titleId = `${id}-title`;
  const resultId = `${id}-result`;
  return (
    <section className="settings-section settings-danger danger-action" aria-labelledby={titleId}>
      <h2 id={titleId}>{t(`danger.${action}.title`)}</h2>
      <h3 className="danger-sub">{t("danger.deletes")}</h3>
      <p>{t(`danger.${action}.deletes`)}</p>
      <h3 className="danger-sub">{t("danger.keeps")}</h3>
      <p>{t(`danger.${action}.keeps`)}</p>
      {action === "reset" && (
        <p>
          {withIslands(t("danger.reset.after", { command: slot("command") }), {
            command: (
              <code className="command-island" dir="ltr">
                <Ltr value={COMMAND} />
              </code>
            ),
          })}
        </p>
      )}
      <form className="danger-form" onSubmit={submit} aria-describedby={refused || deleted ? resultId : undefined}>
        <div className="field">
          <label htmlFor={`${id}-password`}>{t("danger.password")}</label>
          <input
            id={`${id}-password`}
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor={`${id}-word`}>{t("danger.type_word", { word })}</label>
          <input
            id={`${id}-word`}
            type="text"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
          />
        </div>
        <div className="action-buttons">
          <button type="submit" className="button button-danger" disabled={!ready}>
            {busy ? t(`danger.${action}.working`) : t(`danger.${action}.go`)}
          </button>
        </div>
      </form>
      {refused && (
        <p id={resultId} className="thread-result" role="alert">
          {refused}
        </p>
      )}
      {deleted && (
        <div id={resultId} role="status" className="danger-result">
          {deleted.length > 0 && deleted.some((d) => d.count > 0) ? (
            <>
              <p>{t("danger.purge.done")}</p>
              <ul className="danger-counts">
                {deleted.map((d) => (
                  <li key={d.kind}>{t(`danger.purge.count.${d.kind}`, countOptions(d.count, i18next.language))}</li>
                ))}
              </ul>
            </>
          ) : (
            <p>{deleted.length > 0 ? t("danger.purge.nothing") : t("danger.purge.done_unknown")}</p>
          )}
        </div>
      )}
    </section>
  );
}
