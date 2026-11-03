import { useTranslation } from "react-i18next";

import { Icon, type IconName } from "../components/Icon";
import { Connection, PlanWindows, useAbout, Versions } from "./AppFooter";
import { openConsole, useConsoleOffered, useConsoleUnavailable } from "./consoleStore";
import { openAccountMenu } from "./IconNav";
import { useLive } from "./live";
import { href } from "./router";

// The phone's More screen (005 FR-025): the places the desktop's icon navigation reaches, and the
// footer's facts (connection, versions and, 008, the plan windows).
export function More({ owner }: { owner: boolean }) {
  const { t } = useTranslation();
  const about = useAbout();
  const { project, projects } = useLive();
  const consoleOffered = useConsoleOffered();
  const consoleMissing = useConsoleUnavailable();
  const here = project ?? projects?.[0]?.project ?? null;
  const row = (icon: IconName, label: string, to: string) => (
    <li>
      <a className="more-row" href={to}>
        <Icon name={icon} size={20} />
        <span>{label}</span>
        <Icon name="forward" size={18} />
      </a>
    </li>
  );
  return (
    <section className="thread more" aria-labelledby="more-title">
      <header className="thread-head">
        <h1 id="more-title" className="thread-title">
          {t("more.title")}
        </h1>
      </header>
      <ul className="more-list">
        {row("home", t("inav.home"), "/")}
        {row("search", t("inav.search"), "/-/search")}
        {row("usage", t("inav.usage"), "/-/usage")}
        {owner && row("projects", t("inav.projects"), "/-/spaces")}
        <li>
          <button type="button" className="more-row" onClick={openAccountMenu}>
            <Icon name="settings" size={20} />
            <span>{t("inav.settings")}</span>
            <Icon name="forward" size={18} />
          </button>
        </li>
        {owner && here && row("settings", t("settings_project.title"), href({ name: "settings", project: here }))}
        {here && row("team", t("agents.title"), href({ name: "manage_agents", project: here }))}
        {owner && row("users", t("inav.users"), "/-/users")}
        {owner && row("check_passing", t("readiness.title"), href({ name: "readiness" }))}
        {owner && row("settings", t("server.title"), href({ name: "server" }))}
        {owner && row("flag", t("danger.title"), href({ name: "danger" }))}
        {consoleOffered && (
          <li>
            <button type="button" className="more-row" onClick={() => openConsole()}>
              <Icon name="shell" size={20} />
              <span>{t("console.title")}</span>
              {consoleMissing && <span className="entry-note">{t("console.unavailable_short")}</span>}
              <Icon name="forward" size={18} />
            </button>
          </li>
        )}
      </ul>
      <p className="more-foot">
        <Connection />
        <Versions about={about} />
        <PlanWindows />
      </p>
    </section>
  );
}
