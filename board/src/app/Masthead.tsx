import { useTranslation } from "react-i18next";

import { api, LANES, type CardData, type Me } from "../api";
import { Ltr } from "../components/Ltr";
import { locales, setLanguage } from "../i18n";
import { applyTheme } from "./theme";

export function Masthead({
  me,
  workspace,
  cards,
  onUsers,
}: {
  me: Me;
  workspace: string | null;
  cards: CardData[];
  onUsers: () => void;
}) {
  const { t, i18n } = useTranslation();
  const ordered = [...cards].sort((a, b) => LANES.indexOf(a.lane) - LANES.indexOf(b.lane));
  const counts = LANES.map((lane) => [lane, cards.filter((c) => c.lane === lane).length] as const).filter(
    ([, n]) => n > 0,
  );

  const changeLanguage = async (code: string) => {
    await setLanguage(code);
    api.updateMe({ locale: code }).catch(() => undefined);
  };
  const changeTheme = (theme: "system" | "light" | "dark") => {
    applyTheme(theme);
    api.updateMe({ theme }).catch(() => undefined);
  };

  return (
    <header className="masthead">
      <div className="masthead-row">
        <h1 className="wordmark">{t("app.name")}</h1>
        {workspace && (
          <span className="workspace-name">
            <Ltr value={workspace} />
          </span>
        )}
        <div className="masthead-tools">
          <label className="visually-hidden" htmlFor="lang">
            {t("settings.language")}
          </label>
          <select
            id="lang"
            className="select"
            value={i18n.language}
            onChange={(e) => void changeLanguage(e.target.value)}
          >
            {locales().map((l) => (
              <option key={l.code} value={l.code} lang={l.code} dir={l.dir}>
                {l.native_name}
              </option>
            ))}
          </select>
          <label className="visually-hidden" htmlFor="theme">
            {t("settings.theme")}
          </label>
          <select
            id="theme"
            className="select"
            defaultValue={me.theme}
            onChange={(e) => changeTheme(e.target.value as "system" | "light" | "dark")}
          >
            <option value="system">{t("settings.theme_system")}</option>
            <option value="light">{t("settings.theme_light")}</option>
            <option value="dark">{t("settings.theme_dark")}</option>
          </select>
          {me.is_owner && (
            <button type="button" className="button" onClick={onUsers}>
              {t("users.title")}
            </button>
          )}
          <button
            type="button"
            className="button"
            onClick={() => api.logout().finally(() => window.dispatchEvent(new Event("rubban:signed-out")))}
          >
            {t("auth.sign_out")}
          </button>
        </div>
      </div>
      {cards.length > 0 && (
        <>
          <div className="sounding" role="img" aria-label={t("board.sounding_label")}>
            {ordered.map((c) => (
              <span
                key={c.id}
                className={`sounding-segment lane-${c.lane}`}
                data-lane={c.lane}
                style={{ ["--seg" as string]: "var(--lane-color)" }}
                title={t("board.sounding_segment", { name: c.name, lane: t(`lanes.${c.lane}`) })}
              />
            ))}
          </div>
          <p className="sounding-legend">
            {counts.map(([lane, n]) => (
              <span key={lane} className={`lane-${lane}`}>
                {t("board.count", { lane: t(`lanes.${lane}`), count: n })}
              </span>
            ))}
          </p>
        </>
      )}
    </header>
  );
}
