import { useEffect, useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, type Browse } from "../api";
import { Ltr } from "../components/Ltr";
import { canRetry, setupErrorText } from "./setupErrors";
import { isInside, parentOf } from "./wizardRules";

// Choose a folder without typing its path (012 research R12): one level at a time inside a scan
// folder, through GET /folders/browse, which lists nothing outside the scan folders and re-checks
// the resolved path as it reads (FR-005). A folder the system refused or that cannot be read is
// shown as such, never opened and never hidden (FR-004). Used for the folder a scan looks in now;
// later for the lead's folder, relocating and adding an agent.

export function FolderPicker({
  root,
  start,
  chooseLabel,
  onPick,
  onCancel,
}: {
  /** The scan folder: browsing never goes above it. */
  root: string;
  start?: string;
  /** What choosing does, worded by the caller (e.g. "Scan this folder"). */
  chooseLabel: string;
  onPick: (path: string) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [at, setAt] = useState(start ?? root);
  // The answer for the folder it was asked about: another folder's is never shown as this one's.
  const [got, setGot] = useState<{ at: string; view: Browse | null; failed: string | null } | null>(null);

  useEffect(() => {
    let live = true;
    api.browse(at).then(
      (view) => live && setGot({ at, view, failed: null }),
      (err: unknown) => live && setGot({ at, view: null, failed: setupErrorText(t, err) }),
    );
    return () => {
      live = false;
    };
  }, [at, t]);
  const view = got?.at === at ? got.view : null;
  const failed = got?.at === at ? got.failed : null;

  const up = parentOf(at);
  const canGoUp = up !== null && at !== root && isInside(up, root);
  return (
    <section className="folder-picker" aria-labelledby={`${id}-h`}>
      <h3 id={`${id}-h`} className="folder-picker-title">
        {t("folder_picker.title")}
      </h3>
      <p className="folder-picker-at">
        <span>{t("folder_picker.current")}</span>{" "}
        <code className="path">
          <Ltr value={view?.path ?? at} />
        </code>
      </p>
      <div className="action-buttons">
        <button type="button" className="button" disabled={!canGoUp} onClick={() => up && setAt(up)}>
          {t("folder_picker.up")}
        </button>
        <button type="button" className="button button-primary" disabled={view === null} onClick={() => onPick(view?.path ?? at)}>
          {chooseLabel}
        </button>
        <button type="button" className="button button-quiet" onClick={onCancel}>
          {t("action.cancel")}
        </button>
      </div>
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
      {view === null && !failed && (
        <p className="thread-record-note" role="status">
          {t("board.loading")}
        </p>
      )}
      {view && view.entries.length === 0 && <p className="thread-record-note">{t("folder_picker.empty")}</p>}
      {view && view.entries.length > 0 && (
        <ul className="folder-list" aria-label={t("folder_picker.list")}>
          {view.entries.map((e) => (
            <li key={e.path} className="folder-row">
              {e.state === "present" ? (
                <button type="button" className="button button-quiet folder-open" onClick={() => setAt(e.path)}>
                  <span aria-hidden="true" className="folder-glyph">
                    ›
                  </span>
                  <Ltr value={e.name} />
                </button>
              ) : (
                <span className="folder-closed">
                  <Ltr value={e.name} />
                  <span className="folder-state">{t(`folder_picker.state.${e.state}`)}</span>
                </span>
              )}
              {e.signals.length > 0 && <Signals signals={e.signals} />}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** What a folder holds, in words (never colour or an icon alone). */
export function Signals({ signals }: { signals: readonly string[] }) {
  const { t } = useTranslation();
  return (
    <ul className="signal-list" aria-label={t("wizard.agents.signals")}>
      {signals.map((s) => (
        <li key={s} className="chip chip-static signal">
          {t(`folder_signal.${s}`, { defaultValue: s })}
        </li>
      ))}
    </ul>
  );
}

/** Add a scan folder by its path (POST /scan-folders): the one place a path is typed, and only
 *  for a folder Rubban may look inside. The service checks it; its refusal is shown in words. */
export function AddScanFolder({ onAdded }: { onAdded: (path: string) => void }) {
  const { t } = useTranslation();
  const id = useId();
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [addFailed, setAddFailed] = useState<{ text: string; retry: boolean } | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  const add = async (e?: FormEvent) => {
    e?.preventDefault();
    const wanted = path.trim();
    if (!wanted) return;
    setBusy(true);
    setAddFailed(null);
    setAdded(null);
    try {
      const f = await api.addScanFolder(wanted);
      setPath("");
      setAdded(f.path);
      onAdded(f.path);
    } catch (err) {
      setAddFailed({ text: setupErrorText(t, err), retry: canRetry(err) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <form className="wizard-add-folder" onSubmit={(e) => void add(e)}>
        <label className="field" htmlFor={`${id}-path`}>
          <span>{t("wizard.folders.add_label")}</span>
          <input
            id={`${id}-path`}
            className="mono"
            dir="ltr"
            autoCapitalize="none"
            autoComplete="off"
            spellCheck={false}
            value={path}
            aria-describedby={`${id}-path-hint`}
            onChange={(e) => setPath(e.target.value)}
          />
          <span id={`${id}-path-hint`} className="field-hint">
            {t("wizard.folders.add_hint")}
          </span>
        </label>
        <div className="action-buttons">
          <button type="submit" className="button button-primary" disabled={busy || path.trim() === ""}>
            {t("wizard.folders.add")}
          </button>
        </div>
      </form>
      {addFailed && (
        <div className="thread-result" role="alert">
          <p>{addFailed.text}</p>
          {addFailed.retry && (
            <button type="button" className="button" disabled={busy} onClick={() => void add()}>
              {t("wizard.try_again")}
            </button>
          )}
        </div>
      )}
      {added && (
        <p className="thread-record-note" role="status">
          {t("wizard.folders.added", { path: added })}
        </p>
      )}
    </>
  );
}

/** Choose a folder inside any scan folder (012: an agent's place, its new place, the lead's
 *  folder): the scan folders listed, one opened at a time in the picker. With none yet, a scan
 *  folder can be added here (its path typed once), so the picker is never a dead end. */
export function ScanFolderPicker({ chooseLabel, onPick, onCancel }: { chooseLabel: string; onPick: (path: string) => void; onCancel: () => void }) {
  const { t } = useTranslation();
  const [folders, setFolders] = useState<string[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [asked, setAsked] = useState(0);
  useEffect(() => {
    let live = true;
    api.scanFolders().then(
      (f) => {
        if (!live) return;
        setFolders(f.map((x) => x.path));
        setFailed(null);
      },
      (err: unknown) => live && setFailed(setupErrorText(t, err)),
    );
    return () => {
      live = false;
    };
  }, [t, asked]);
  return (
    <div className="scan-folder-picker">
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
      {folders === null && !failed && (
        <p className="thread-record-note" role="status">
          {t("board.loading")}
        </p>
      )}
      {folders !== null && folders.length === 0 && (
        <>
          <p className="thread-record-note">{t("wizard.folders.none")}</p>
          <AddScanFolder onAdded={() => setAsked((n) => n + 1)} />
        </>
      )}
      {folders !== null && folders.length > 0 && (
        <ul className="scan-folders" aria-label={t("wizard.folders.list")}>
          {folders.map((f) => (
            <li key={f} className="scan-folder">
              <code className="path">
                <Ltr value={f} />
              </code>
              {open === f ? (
                <FolderPicker root={f} chooseLabel={chooseLabel} onPick={onPick} onCancel={() => setOpen(null)} />
              ) : (
                <div className="action-buttons">
                  <button type="button" className="button" onClick={() => setOpen(f)}>
                    {t("wizard.folders.browse")}
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      <div className="action-buttons">
        <button type="button" className="button button-quiet" onClick={onCancel}>
          {t("action.cancel")}
        </button>
      </div>
    </div>
  );
}
