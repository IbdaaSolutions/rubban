import { useTranslation } from "react-i18next";

import { Ltr } from "../components/Ltr";
import { Menu } from "../components/Menu";
import { countOptions } from "../components/numbers";
import { ProjectState } from "./Home";
import { useLive } from "./live";
import { openProjectHref } from "./router";
import { groupBySpace, inFilter, NO_SPACE, shownFilter, useSpaceFilter, useSpaces } from "./spaceList";
import { SpaceName } from "./Spaces";

// The project switcher (002 US3, FR-021): which project is shown, and how many sessions need you
// in the others, so nothing waiting elsewhere goes unnoticed. Offline it counts nothing: the
// numbers would be last known, not current (as the header's own count). Projects are grouped by
// space, projects in no space last (US7). A space filter chosen on Home narrows the list too, and
// says so with a way back to every space; the count still covers every project.
export function ProjectSwitcher() {
  const { t, i18n } = useTranslation();
  const { projects, project, online } = useLive();
  const spaces = useSpaces();
  const [chosen, choose] = useSpaceFilter();
  if (!projects || projects.length === 0) return null;
  const filter = shownFilter(chosen, spaces);
  const groups = groupBySpace(
    projects.filter((p) => inFilter(p, filter, spaces)),
    spaces,
  );
  const grouped = groups.some((g) => g.name !== null);
  const others = online ? projects.filter((p) => p.project !== project).reduce((n, p) => n + p.needs_you, 0) : 0;
  const label =
    project === null
      ? t("switcher.label_none")
      : others > 0
        ? t("switcher.label_needs", countOptions(others, i18n.language, { name: project }))
        : t("switcher.label", { name: project });
  return (
    <div className="switcher">
      <Menu
        label={label}
        align="start"
        button={
          <span className="switcher-button" aria-hidden="true">
            <span className="switcher-name">{project === null ? t("home.title") : <Ltr value={project} />}</span>
            {others > 0 && <span className="switcher-badge">{others}</span>}
            <span className="switcher-caret">▾</span>
          </span>
        }
      >
        {(close) => (
          <ul className="switcher-list">
            <li>
              <a className="menu-item" href="/" onClick={close}>
                {t("home.title")}
              </a>
            </li>
            {filter !== "" && (
              <li>
                <button type="button" className="menu-item switcher-all" onClick={() => choose("")}>
                  {filter === NO_SPACE ? t("spaces.showing_none") : t("spaces.showing", { space: spaces?.spaces.find((s) => s.name === filter)?.title || filter })}
                </button>
              </li>
            )}
            {groups.map((g) => (
              <li key={g.name ?? ":none"} className="switcher-group">
                {grouped && (
                  <span className="switcher-group-title" id={`switcher-${g.name ?? ":none"}`}>
                    <SpaceName name={g.name} spaces={spaces} />
                  </span>
                )}
                <ul className="switcher-list" aria-labelledby={grouped ? `switcher-${g.name ?? ":none"}` : undefined}>
                  {g.projects.map((p) => (
                  <li key={p.project}>
                    <a
                      className="menu-item switcher-item"
                      href={openProjectHref(p.project)}
                      aria-current={p.project === project ? "page" : undefined}
                      onClick={close}
                    >
                      <ProjectState state={p.state} compact />
                      <Ltr value={p.project} />
                      {online && p.needs_you > 0 && (
                        <span className="pill pill-attention">{t("header.needs_you", countOptions(p.needs_you, i18n.language))}</span>
                      )}
                    </a>
                  </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        )}
      </Menu>
    </div>
  );
}
