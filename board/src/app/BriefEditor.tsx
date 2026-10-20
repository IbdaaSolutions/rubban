import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type Brief, type ConversationItem } from "../api";
import { Ltr } from "../components/Ltr";
import { Confirm, refusalText } from "./ConversationActions";
import { fullTime } from "./DateGroups";

// The project brief (002 US6, FR-050 to FR-053; owner only, on the project's settings): shared
// instructions and reference documents, kept in Rubban's own config and never in a member. The lead
// always gets it; members only when ticked (the member list below it). Each save is a new
// revision. Saving over someone else's newer save is never silent: the editor shows theirs and
// asks which to keep.

/** A size as the locale writes it, with its unit (Constitution XI: numbers with units). */
export function sizeText(bytes: number, locale: string): string {
  const [value, unit] = bytes < 1024 ? [bytes, "byte"] : bytes < 1024 * 1024 ? [bytes / 1024, "kilobyte"] : [bytes / 1024 / 1024, "megabyte"];
  return new Intl.NumberFormat(locale, { style: "unit", unit, unitDisplay: "short", maximumFractionDigits: 1 }).format(value);
}

function Revision({ brief }: { brief: Brief }) {
  const { t, i18n } = useTranslation();
  if (brief.revision === null) return <p className="thread-record-note">{t("brief.none")}</p>;
  const time = brief.updated_at ? fullTime(brief.updated_at, i18n.language) : null;
  return (
    <p className="thread-record-note brief-revision">
      {time && brief.updated_by
        ? t("brief.revision_by", { revision: brief.revision, time, user: brief.updated_by })
        : time
          ? t("brief.revision_at", { revision: brief.revision, time })
          : t("brief.revision", { revision: brief.revision })}
    </p>
  );
}

export function BriefEditor({ project }: { project: string }) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [brief, setBrief] = useState<Brief | null>(null);
  const [text, setText] = useState("");
  const [base, setBase] = useState<number | null>(null); // the revision this text was edited from
  const [newer, setNewer] = useState<Brief | null>(null); // someone else's save, after a refusal
  const [saved, setSaved] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);

  const shown = (b: Brief) => {
    setBrief(b);
    setText(b.instructions);
    setBase(b.revision);
    setNewer(null);
  };
  useEffect(() => {
    let stale = false;
    api.brief(project).then(
      (b) => {
        if (!stale) shown(b);
      },
      (err: unknown) => {
        if (!stale) setFailed(refusalText(t, err));
      },
    );
    return () => {
      stale = true;
    };
  }, [project, t]);

  const act = async (fn: () => Promise<Brief>, keepText = false) => {
    setBusy(true);
    setSaved(false);
    setFailed(null);
    try {
      const b = await fn();
      if (keepText) {
        // A document changed: the text being edited stays as typed, its base unchanged.
        setBrief(b);
      } else shown(b);
      setSaved(true);
    } catch (err) {
      setFailed(refusalText(t, err));
      if (err instanceof ApiError && err.code === "stale_revision") {
        // Shown beside the user's own text; nothing of either is thrown away.
        api.brief(project).then(setNewer, () => undefined);
      }
    } finally {
      setBusy(false);
    }
  };
  const save = (over: Brief | null = null) => void act(() => api.saveBrief(project, text, over ? over.revision : base));

  return (
    <section className="panel panel-wide settings-section brief" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="sheet-title">
        {t("brief.title")}
      </h2>
      <p className="thread-record-note">{t("brief.note")}</p>
      {brief === null ? (
        !failed && <p className="empty">{t("board.loading")}</p>
      ) : (
        <>
          <Revision brief={brief} />
          <form
            className="brief-form"
            onSubmit={(e) => {
              e.preventDefault();
              save();
            }}
          >
            <label className="field" htmlFor={`${id}-text`}>
              <span>{t("brief.instructions")}</span>
              <textarea
                id={`${id}-text`}
                className="message-box brief-text"
                dir="auto"
                rows={8}
                value={text}
                aria-describedby={`${id}-hint`}
                onChange={(e) => {
                  setText(e.target.value);
                  setSaved(false);
                }}
              />
            </label>
            <p id={`${id}-hint`} className="thread-record-note">
              {t("brief.instructions_hint")}
            </p>
            <div className="action-buttons">
              <button type="submit" className="button button-primary" disabled={busy || newer !== null}>
                {t("brief.save")}
              </button>
            </div>
          </form>
          {newer && (
            <div className="action-card action-waiting" role="group" aria-label={t("brief.newer_title")}>
              <p className="action-title">{t("brief.newer_title")}</p>
              <Revision brief={newer} />
              <div className="plan-text brief-newer" dir="auto" tabIndex={0} role="region" aria-label={t("brief.newer_text")}>
                {newer.instructions}
              </div>
              <div className="action-buttons">
                <button type="button" className="button button-danger" disabled={busy} onClick={() => save(newer)}>
                  {t("brief.keep_mine")}
                </button>
                <button type="button" className="button" disabled={busy} onClick={() => shown(newer)}>
                  {t("brief.use_saved")}
                </button>
              </div>
            </div>
          )}
          <h3 className="brief-docs-title">{t("brief.docs")}</h3>
          <p className="thread-record-note">{t("brief.docs_hint")}</p>
          {brief.docs.length === 0 ? (
            <p className="empty">{t("brief.docs_empty")}</p>
          ) : (
            <ul className="preset-list brief-docs">
              {brief.docs.map((d) => (
                <li key={d.name} className="preset-item brief-doc">
                  <span className="brief-doc-name">
                    <Ltr value={d.name} />
                    <span className="thread-age">{sizeText(d.size, i18n.language)}</span>
                  </span>
                  {removing === d.name ? (
                    <Confirm
                      text={t("brief.confirm_remove", { name: d.name })}
                      confirmLabel={t("brief.remove")}
                      onConfirm={() => {
                        setRemoving(null);
                        void act(() => api.removeBriefDoc(project, d.name), true);
                      }}
                      onCancel={() => setRemoving(null)}
                    />
                  ) : (
                    <button
                      type="button"
                      className="button button-danger"
                      disabled={busy}
                      aria-label={t("brief.remove_named", { name: d.name })}
                      onClick={() => setRemoving(d.name)}
                    >
                      {t("brief.remove")}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          <label className="field" htmlFor={`${id}-doc`}>
            <span>{t("brief.add_doc")}</span>
            <input
              id={`${id}-doc`}
              type="file"
              disabled={busy}
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = ""; // the same file can be chosen again after a refusal
                if (file) void act(() => api.addBriefDoc(project, file), true);
              }}
            />
          </label>
        </>
      )}
      {busy && (
        <p className="thread-record-note" role="status">
          {t("brief.saving")}
        </p>
      )}
      {saved && !busy && (
        <p className="thread-record-note" role="status">
          {t("settings_project.saved")}
        </p>
      )}
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
    </section>
  );
}

/** Which brief revision a conversation started with; when the brief has moved on, says so and what
 * resuming may mean (US6 scenario 4, FR-052). Never which instructions are in effect now. */
export function BriefNotice({ conversation }: { conversation: ConversationItem }) {
  const { t } = useTranslation();
  const started = conversation.brief_revision_started ?? null;
  const current = conversation.brief_revision_current ?? null;
  if (started === null) return null;
  if (!conversation.brief_outdated) return <p className="thread-record-note">{t("brief.started_with", { revision: started })}</p>;
  return (
    <div className="thread-notice brief-outdated" role="note">
      <p>{current !== null ? t("brief.outdated", { started, current }) : t("brief.outdated_unknown", { started })}</p>
      <p>{t("brief.outdated_resume")}</p>
    </div>
  );
}
