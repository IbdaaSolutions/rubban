import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type Me } from "../api";
import { Menu } from "../components/Menu";
import { countOptions, formatCount } from "../components/numbers";
import { locales, setLanguage } from "../i18n";
import { needsYou, ROOM, useLive } from "./live";
import { PaletteButton } from "./CommandPalette";
import { ProjectSwitcher } from "./ProjectSwitcher";
import { go, threadHref } from "./router";
import { applyTheme, type Theme } from "./theme";

// One compact row (FR-095, SC-011): the name (Home), the project switcher, how many sessions of
// this project need you, the connection, and an account menu holding every setting.
export function Header({ me }: { me: Me }) {
  const { t, i18n } = useTranslation();
  const { cards, online, project } = useLive();
  const [theme, setTheme] = useState<Theme>(me.theme);
  // A choice that was not saved says so: it applies now, but would be lost on the next visit.
  const [unsaved, setUnsaved] = useState(false);
  const save = (change: { theme?: Theme; locale?: string }) =>
    api.updateMe(change).then(
      () => setUnsaved(false),
      () => setUnsaved(true),
    );
  // One count for the pill and the tab title. Offline, the cards are last known, not current,
  // so nothing is counted (akhiq T090 cycles 5-6).
  const waiting = online ? (cards ?? []).filter(needsYou) : [];

  useEffect(() => {
    const name = t("app.name");
    document.title = waiting.length
      ? t("header.title_count", countOptions(waiting.length, i18n.language, { name }))
      : name;
  }, [waiting.length, t, i18n.language]);

  const changeTheme = (next: Theme) => {
    setTheme(next);
    applyTheme(next);
    void save({ theme: next });
  };
  const changeLanguage = async (code: string) => {
    try {
      await setLanguage(code);
    } catch {
      setUnsaved(true); // the language could not load: it neither applies nor is saved
      return;
    }
    void save({ locale: code });
  };
  const first = waiting[0];

  return (
    <header className="header">
      <a className="wordmark" href="#/">
        {t("app.name")}
      </a>
      <ProjectSwitcher />
      <div className="header-end">
        <PaletteButton />
        {!online && (
          <span className="pill pill-warn" role="status">
            {t("header.reconnecting")}
          </span>
        )}
        {!online ? null : waiting.length > 0 && first ? (
          <a
            className="pill pill-attention"
            href={threadHref(project, first.kind === "lead_session" ? ROOM : first.name)}
          >
            {/* Phones show the count alone (room for the switcher); the sentence is always read. */}
            <span className="pill-count" aria-hidden="true">
              {formatCount(waiting.length, i18n.language)}
            </span>
            <span className="pill-text">{t("header.needs_you", countOptions(waiting.length, i18n.language))}</span>
          </a>
        ) : (
          cards && <span className="pill">{t("header.all_clear")}</span>
        )}
        <Menu
          openOn="rubban:account-menu"
          label={t("account.menu")}
          button={
            <span className="avatar" aria-hidden="true">
              {(
                Array.from(me.display_name || me.username)[0] ?? ""
              ).toUpperCase()}
            </span>
          }
        >
          {(close) => (
            <>
              <p className="menu-title">
                <bdi>{me.display_name || me.username}</bdi>
              </p>
              <label className="field">
                <span>{t("settings.language")}</span>
                <select
                  id="lang"
                  className="select"
                  value={i18n.language}
                  onChange={(e) => void changeLanguage(e.target.value)}
                >
                  {locales().map((l) => (
                    <option
                      key={l.code}
                      value={l.code}
                      lang={l.code}
                      dir={l.dir}
                    >
                      {l.native_name}
                    </option>
                  ))}
                </select>
              </label>
              <fieldset className="segmented">
                <legend>{t("settings.theme")}</legend>
                {(["system", "light", "dark"] as const).map((v) => (
                  <label key={v} className="segment">
                    <input
                      type="radio"
                      name="theme"
                      value={v}
                      checked={theme === v}
                      onChange={() => changeTheme(v)}
                    />
                    <span>{t(`settings.theme_${v}`)}</span>
                  </label>
                ))}
              </fieldset>
              {unsaved && (
                <p className="menu-note" role="status">
                  {t("settings.not_saved")}
                </p>
              )}
              {me.is_owner && (
                <button
                  type="button"
                  className="menu-item"
                  onClick={() => {
                    close();
                    go({ name: "users" });
                  }}
                >
                  {t("users.title")}
                </button>
              )}
              {me.is_owner && (
                <button
                  type="button"
                  className="menu-item"
                  onClick={() => {
                    close();
                    go({ name: "spaces" });
                  }}
                >
                  {t("spaces.title")}
                </button>
              )}
              <button
                type="button"
                className="menu-item"
                onClick={() =>
                  api
                    .logout()
                    .finally(() =>
                      window.dispatchEvent(new Event("rubban:signed-out")),
                    )
                }
              >
                {t("auth.sign_out")}
              </button>
            </>
          )}
        </Menu>
      </div>
    </header>
  );
}
