import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type Space } from "../api";
import { Ltr } from "../components/Ltr";
import { Confirm, refusalText } from "./ConversationActions";
import { useLive } from "./live";
import { NO_SPACE, reloadSpaces, shownFilter, useSpaces, type SpaceList } from "./spaceList";

// Spaces (002 US7, FR-060 to FR-062): the owner creates, renames, orders and deletes spaces and
// puts each project in at most one. Deleting a space never deletes a project: its projects move to
// "No space", and the confirmation says so. A space shares nothing between its projects.

/** A space as people read it: its title (any language) when known, else its name. */
export function SpaceName({ name, spaces }: { name: string | null; spaces: SpaceList | null }) {
  const { t } = useTranslation();
  if (name === null) return <>{t("spaces.none")}</>;
  const title = spaces?.spaces.find((s) => s.name === name)?.title;
  return title ? <bdi dir="auto">{title}</bdi> : <Ltr value={name} />;
}

/** The space filter (Home, search): every space, one space, or projects in no space. */
export function SpaceFilter({
  value,
  onChange,
  spaces,
  id,
  none = true,
}: {
  value: string;
  onChange: (value: string) => void;
  spaces: SpaceList | null;
  id: string;
  /** Offer "No space" (Home, the switcher); search filters by a named space only. */
  none?: boolean;
}) {
  const { t } = useTranslation();
  if (!spaces || spaces.spaces.length === 0) return null; // no spaces: nothing to filter by
  return (
    <label className="field space-filter" htmlFor={id}>
      <span>{t("spaces.filter")}</span>
      <select id={id} className="select" value={shownFilter(value, spaces)} onChange={(e) => onChange(e.target.value)}>
        <option value="">{t("spaces.all")}</option>
        {spaces.spaces.map((s) => (
          <option key={s.name} value={s.name}>
            {s.title || s.name}
          </option>
        ))}
        {none && <option value={NO_SPACE}>{t("spaces.none")}</option>}
      </select>
    </label>
  );
}

export function Spaces() {
  const { t } = useTranslation();
  const { projects } = useLive();
  const spaces = useSpaces();
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Every change is read back from the service; nothing is shown as done before it says so.
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setFailed(null);
    try {
      await fn();
    } catch (err) {
      setFailed(refusalText(t, err));
    } finally {
      await reloadSpaces();
      setBusy(false);
    }
  };
  const all = (projects ?? []).map((p) => p.project);

  return (
    <section className="thread spaces" aria-labelledby="spaces-title">
      <header className="thread-head">
        <div className="thread-title-block">
          <h1 id="spaces-title" className="thread-title">
            {t("spaces.title")}
          </h1>
        </div>
      </header>
      <div className="history-body settings-body">
        <p className="thread-record-note">{t("spaces.note")}</p>
        {failed && (
          <p className="thread-result" role="alert">
            {failed}
          </p>
        )}
        <NewSpace busy={busy} act={act} />
        {spaces === null ? (
          <p className="empty">{t("board.loading")}</p>
        ) : (
          <>
            {spaces.spaces.length === 0 && <p className="empty">{t("spaces.empty")}</p>}
            {spaces.spaces.map((s, i) => (
              <SpaceItem
                key={s.name}
                space={s}
                position={i}
                count={spaces.spaces.length}
                spaces={spaces}
                all={all}
                busy={busy}
                act={act}
              />
            ))}
            <section className="panel panel-wide settings-section" aria-labelledby="spaces-unassigned">
              <h2 id="spaces-unassigned" className="sheet-title">
                {t("spaces.none")}
              </h2>
              {spaces.unassigned.length === 0 ? (
                <p className="empty">{t("spaces.none_empty")}</p>
              ) : (
                <ul className="space-projects">
                  {spaces.unassigned.map((p) => (
                    <li key={p}>
                      <Ltr value={p} />
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
        {busy && (
          <p className="thread-record-note" role="status">
            {t("brief.saving")}
          </p>
        )}
      </div>
    </section>
  );
}

function NewSpace({ busy, act }: { busy: boolean; act: (fn: () => Promise<unknown>) => Promise<void> }) {
  const { t } = useTranslation();
  const ids = { name: useId(), title: useId() };
  const [name, setName] = useState("");
  const [title, setTitle] = useState("");
  return (
    <form
      className="panel panel-wide settings-section"
      aria-labelledby={`${ids.name}-h`}
      onSubmit={(e) => {
        e.preventDefault();
        void act(async () => {
          await api.createSpace(name.trim(), title.trim());
          setName("");
          setTitle("");
        });
      }}
    >
      <h2 id={`${ids.name}-h`} className="sheet-title">
        {t("spaces.add")}
      </h2>
      <label className="field" htmlFor={ids.title}>
        <span>{t("spaces.space_title")}</span>
        <input id={ids.title} dir="auto" required maxLength={60} value={title} onChange={(e) => setTitle(e.target.value)} />
      </label>
      <label className="field" htmlFor={ids.name}>
        <span>{t("spaces.name")}</span>
        <input
          id={ids.name}
          dir="ltr"
          required
          pattern="[a-z0-9\-]{1,32}"
          aria-describedby={`${ids.name}-hint`}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <p id={`${ids.name}-hint`} className="thread-record-note">
        {t("spaces.name_hint")}
      </p>
      <div className="action-buttons">
        <button type="submit" className="button button-primary" disabled={busy}>
          {t("spaces.create")}
        </button>
      </div>
    </form>
  );
}

/** 012 FR-021: the archived projects, so a space names them as archived (back in it when
 *  restored), never as gone. Empty until read; a failed read leaves them as the service names them. */
function useArchived(): ReadonlySet<string> {
  const [names, setNames] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => {
    let live = true;
    api.archivedProjects().then(
      (r) => live && setNames(new Set((r.projects ?? []).map((p) => p.project))),
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, []);
  return names;
}

function SpaceItem({
  space,
  position,
  count,
  spaces,
  all,
  busy,
  act,
}: {
  space: Space;
  position: number;
  count: number;
  spaces: SpaceList;
  all: string[];
  busy: boolean;
  act: (fn: () => Promise<unknown>) => Promise<void>;
}) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [title, setTitle] = useState(space.title);
  const [deleting, setDeleting] = useState(false);
  const label = space.title || space.name;
  const archivedSet = useArchived();
  const archived = space.missing.filter((n) => archivedSet.has(n));
  const missing = space.missing.filter((n) => !archivedSet.has(n));
  const elsewhere = (p: string) => spaces.spaces.find((s) => s.name !== space.name && s.projects.includes(p)) ?? null;
  // The whole list, in order (the service refuses names that are not projects now).
  const put = (projects: string[]) => act(() => api.setSpaceProjects(space.name, projects));

  return (
    <section className="panel panel-wide settings-section space-item" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="sheet-title">
        <bdi dir="auto">{label}</bdi>
      </h2>
      <p className="thread-record-note">
        <Ltr value={space.name} />
      </p>
      <form
        className="space-rename"
        onSubmit={(e) => {
          e.preventDefault();
          void act(() => api.updateSpace(space.name, { title: title.trim() }));
        }}
      >
        <label className="field" htmlFor={`${id}-title`}>
          <span>{t("spaces.space_title")}</span>
          <input id={`${id}-title`} dir="auto" required maxLength={60} value={title} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <div className="action-buttons">
          <button type="submit" className="button" disabled={busy || title.trim() === space.title}>
            {t("spaces.rename")}
          </button>
          <button
            type="button"
            className="button"
            disabled={busy || position === 0}
            aria-label={t("spaces.move_up", { name: label })}
            onClick={() => void act(() => api.updateSpace(space.name, { position: position - 1 }))}
          >
            {t("spaces.up")}
          </button>
          <button
            type="button"
            className="button"
            disabled={busy || position === count - 1}
            aria-label={t("spaces.move_down", { name: label })}
            onClick={() => void act(() => api.updateSpace(space.name, { position: position + 1 }))}
          >
            {t("spaces.down")}
          </button>
        </div>
      </form>
      <fieldset className="choices">
        <legend className="choices-legend">{t("spaces.projects")}</legend>
        {all.length === 0 && <p className="empty">{t("board.no_workspace_title")}</p>}
        {all.map((p) => {
          const other = elsewhere(p);
          const inside = space.projects.includes(p);
          return (
            <label key={p} className="choice">
              <input
                type="checkbox"
                checked={inside}
                disabled={busy}
                onChange={(e) => void put(e.target.checked ? [...space.projects, p] : space.projects.filter((x) => x !== p))}
              />
              <span>
                <Ltr value={p} />
                {other && <span className="choice-hint">{t("spaces.elsewhere", { space: other.title || other.name })}</span>}
              </span>
            </label>
          );
        })}
      </fieldset>
      {missing.length > 0 && (
        <p className="thread-notice">{t("spaces.missing", { names: new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(missing) })}</p>
      )}
      {archived.length > 0 && (
        <p className="thread-record-note">{t("spaces.archived_here", { names: new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(archived) })}</p>
      )}
      {deleting ? (
        <Confirm
          text={t("spaces.confirm_delete", { name: label })}
          confirmLabel={t("spaces.delete")}
          onConfirm={() => {
            setDeleting(false);
            void act(() => api.deleteSpace(space.name));
          }}
          onCancel={() => setDeleting(false)}
        />
      ) : (
        <div className="action-buttons">
          <button type="button" className="button button-danger" disabled={busy} onClick={() => setDeleting(true)}>
            {t("spaces.delete")}
          </button>
        </div>
      )}
    </section>
  );
}
