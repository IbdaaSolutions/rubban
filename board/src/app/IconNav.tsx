import { useTranslation } from "react-i18next";

import { Icon, type IconName } from "../components/Icon";
import type { Route } from "./router";

// The desktop's icon navigation (005 FR-025), from 1280px: Home, Search, Projects and spaces,
// Usage (008, every signed-in user), Settings (the account menu: language, theme, sign out) and
// Users for the owner. Each has its name under its icon. Activity, Help and Ask Rubban wait for
// their specs.
export function openAccountMenu(): void {
  window.dispatchEvent(new Event("rubban:account-menu"));
}

export function IconNav({ route, owner }: { route: Route; owner: boolean }) {
  const { t } = useTranslation();
  const item = (name: IconName, label: string, href: string, current: boolean) => (
    <a className="inav-i" href={href} aria-current={current ? "page" : undefined}>
      <Icon name={name} size={20} />
      <span>{label}</span>
    </a>
  );
  return (
    <nav className="inav" aria-label={t("inav.label")}>
      {item("home", t("inav.home"), "/", route.name === "home" || route.name === "queue")}
      {item("search", t("inav.search"), "/-/search", route.name === "search")}
      {item("usage", t("inav.usage"), "/-/usage", route.name === "usage")}
      {owner && item("projects", t("inav.projects"), "/-/spaces", route.name === "spaces")}
      <button type="button" className="inav-i" onClick={openAccountMenu}>
        <Icon name="settings" size={20} />
        <span>{t("inav.settings")}</span>
      </button>
      {owner && item("users", t("inav.users"), "/-/users", route.name === "users")}
    </nav>
  );
}
