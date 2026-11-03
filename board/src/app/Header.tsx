import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type Me } from "../api";
import { Icon } from "../components/Icon";
import { Menu } from "../components/Menu";
import { Modal } from "../components/Modal";
import { countOptions, formatCount } from "../components/numbers";
import { locales, setLanguage } from "../i18n";
import { useLayout } from "./layout";
import { useLive } from "./live";
import { entryId, queueOf } from "./Queue";
import { useNeedsYouCount } from "./needsCount";
import { PaletteButton } from "./CommandPalette";
import { Appearance } from "./Appearance";
import { APPEARANCE_EVENT, openAppearance } from "./appearanceStore";
import { openConsole, useConsoleOffered, useConsoleUnavailable } from "./consoleStore";
import { ProjectSwitcher } from "./ProjectSwitcher";
import { prefWriter, type Field } from "./prefs";
import { go, itemHref, projectHref } from "./router";
import { railHidden } from "./viewPrefs";
import { applyComic, applyHalo, applyPalette, applyTheme, knownPalette, type Palette, type Theme } from "./theme";

const ACCOUNT_EVENT = "rubban:account-menu"; // IconNav's and More's Settings (005)

// One compact row (FR-095, SC-011): the name (Home), the project switcher, how many sessions
// need you across every project (010 FR-014: the Needs you tab's count), the connection, and
// an account menu holding every setting. On a phone the account menu opens as a bottom sheet
// (010 FR-015). 014: the menu is grouped and short (FR-015); how the board looks is chosen in the
// Appearance dialog, which Header holds with the choices and their saving (FR-013).
export function Header({ me, rail }: { me: Me; /** The conversations pane: shown, hidden, or not offered here. */ rail?: boolean }) {
  const { t, i18n } = useTranslation();
  const { online, projects } = useLive();
  const phone = useLayout() === "phone";
  const [theme, setTheme] = useState<Theme>(me.theme);
  const [palette, setPalette] = useState<Palette>(() => knownPalette(me.palette));
  const [comic, setComic] = useState(() => me.comic === true);
  const [halo, setHalo] = useState(() => me.halo !== false);
  const [sheet, setSheet] = useState(false);
  const [appearance, setAppearance] = useState(false);
  const avatar = useRef<HTMLButtonElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null); // the desktop menu's, for focus to return to
  const appearanceFrom = useRef<HTMLElement | null>(null); // what opened Appearance
  const appearanceBack = useRef<HTMLElement | null>(null); // where its focus goes when it closes
  // A choice that was not saved says so: it applies now, but would be lost on the next visit.
  // ``failed`` is the writer's (the fields the service has not stored); ``langTried`` a language
  // that could not even load, so it neither applies nor is saved.
  const [failed, setFailed] = useState<ReadonlySet<Field>>(() => new Set());
  const [langTried, setLangTried] = useState<string | null>(null);
  const unsaved: ReadonlySet<Field> = langTried === null ? failed : new Set([...failed, "locale"]);
  // One write at a time, the newest choice last (010 review): see prefs.ts.
  const [writer] = useState(() => prefWriter((change) => api.updateMe(change), setFailed));
  const save = (change: { theme?: Theme; locale?: string; palette?: Palette; comic?: boolean; halo?: boolean }) => writer.write(change);
  // One count for the pill and the tab title, every project's, as the phone's Needs you tab
  // counts (010 FR-014); offline nothing is counted (akhiq T090 cycles 5-6).
  const count = useNeedsYouCount();

  useEffect(() => {
    const name = t("app.name");
    document.title = count
      ? t("header.title_count", countOptions(count, i18n.language, { name }))
      : name;
  }, [count, t, i18n.language]);

  const changeTheme = (next: Theme) => {
    setTheme(next);
    applyTheme(next);
    save({ theme: next });
  };
  // Applies at once, without a reload, and is saved to the user like the theme (FR-004, FR-005).
  const changePalette = (next: Palette) => {
    setPalette(applyPalette(next));
    save({ palette: next });
  };
  // 014: two independent choices: Comic style is the whole board's style, the cloud halo what
  // floats (with both, floating surfaces show the halo instead of comic's hard shadow, halo.css).
  const changeComic = (on: boolean) => {
    setComic(applyComic(on));
    save({ comic: on });
  };
  const changeHalo = (on: boolean) => {
    setHalo(applyHalo(on));
    save({ halo: on });
  };

  // On a phone, Settings elsewhere (IconNav, More) opens the sheet; the desktop Menu listens itself.
  useEffect(() => {
    if (!phone) return;
    const open = () => setSheet(true);
    window.addEventListener(ACCOUNT_EVENT, open);
    return () => window.removeEventListener(ACCOUNT_EVENT, open);
  }, [phone]);
  const changeLanguage = async (code: string) => {
    try {
      await setLanguage(code);
    } catch {
      setLangTried(code); // the language could not load: it neither applies nor is saved
      return;
    }
    setLangTried(null);
    save({ locale: code });
  };
  // Try again (FR-013): the current value of each choice not saved, sent again; nothing is queued.
  const retry = () => {
    if (langTried !== null) void changeLanguage(langTried);
    const current = { locale: i18n.language, theme, palette, comic, halo };
    const again: Partial<typeof current> = {};
    for (const f of failed) Object.assign(again, { [f]: current[f] });
    if (Object.keys(again).length > 0) save(again);
  };

  // 014: Appearance opens from the menu and the palette (appearanceStore.ts), at every width.
  useEffect(() => {
    const open = () => {
      appearanceFrom.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      setAppearance(true);
    };
    window.addEventListener(APPEARANCE_EVENT, open);
    return () => window.removeEventListener(APPEARANCE_EVENT, open);
  }, []);
  const closeAppearance = () => {
    // Back to what opened it, or to the account button if that has gone (FR-014).
    const from = appearanceFrom.current;
    appearanceBack.current = from && from !== document.body && from.isConnected ? from : phone ? avatar.current : menuButton.current;
    setAppearance(false);
  };
  // The summary under the menu's Appearance entry: palette · mode (· what is on).
  const effects = [comic && t("settings.comic_style"), halo && t("settings.halo")].filter((e): e is string => !!e);
  const summaryOptions = {
    palette: t(`settings.colours_${palette}`),
    theme: t(`settings.theme_${theme}`),
    effects: new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(effects),
  };
  const summary = effects.length > 0 ? t("settings.appearance_summary_effects", summaryOptions) : t("settings.appearance_summary", summaryOptions);
  // 012 US9: the count opens the first item waiting (Home's queue order) over the page.
  const first = online && projects ? queueOf(projects)[0] : undefined;
  const initial = (
    <span className="avatar" aria-hidden="true">
      {(Array.from(me.display_name || me.username)[0] ?? "").toUpperCase()}
    </span>
  );
  const consoleOffered = useConsoleOffered();
  const consoleMissing = useConsoleUnavailable();
  const accountBody = (close: () => void) => (
    <>
      {!phone && (
        <p className="menu-title">
          <bdi>{me.display_name || me.username}</bdi>
        </p>
      )}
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
      <button
        type="button"
        className="menu-item menu-entry"
        onClick={() => {
          close();
          // After the menu has given focus back to its button, so Appearance returns it there.
          window.setTimeout(openAppearance, 0);
        }}
      >
        {t("settings.appearance")}
        <span className="entry-note">{summary}</span>
      </button>
      {unsaved.size > 0 && (
        <p className="menu-note" role="status">
          {t("settings.not_saved")}
        </p>
      )}
      {me.is_owner && (
        <>
          <hr className="menu-rule" />
          <p className="menu-heading">{t("settings.menu_workspace")}</p>
        </>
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
      {me.is_owner && (
        <button
          type="button"
          className="menu-item"
          onClick={() => {
            close();
            go({ name: "readiness" });
          }}
        >
          {t("readiness.title")}
        </button>
      )}
      {me.is_owner && (
        <button
          type="button"
          className="menu-item"
          onClick={() => {
            close();
            go({ name: "server" });
          }}
        >
          {t("server.title")}
        </button>
      )}
      {me.is_owner && (
        <button
          type="button"
          className="menu-item"
          onClick={() => {
            close();
            go({ name: "danger" });
          }}
        >
          {t("danger.title")}
        </button>
      )}
      {consoleOffered && <hr className="menu-rule" />}
      {consoleOffered && (
        <button
          type="button"
          className="menu-item"
          onClick={() => {
            close();
            // After the menu has given focus back to its button, so the console's Close takes it.
            const from = phone ? avatar.current : menuButton.current;
            window.setTimeout(() => openConsole(from), 0);
          }}
        >
          {t("console.title")}
          {consoleMissing && <span className="entry-note">{t("console.unavailable_short")}</span>}
        </button>
      )}
      <hr className="menu-rule" />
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
  );

  return (
    <header className="header">
      {rail !== undefined && (
        // Shown or hidden on this device, for the page's room; the button stays where it was.
        <button
          type="button"
          className="button button-quiet icon-button rail-toggle"
          aria-label={t(rail ? "pane.rail_hide" : "pane.rail_show")}
          title={t(rail ? "pane.rail_hide" : "pane.rail_show")}
          onClick={() => railHidden.set(rail)}
        >
          <Icon name="rail" />
        </button>
      )}
      <a className="wordmark" href="/">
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
        {!online || count === null ? null : count > 0 ? (
          <a
            className="pill pill-attention"
            href={first ? itemHref(entryId(first)) : projectHref(null)}
          >
            {/* Phones show the count alone (room for the switcher); the sentence is always read. */}
            <span className="pill-count" aria-hidden="true">
              {formatCount(count, i18n.language)}
            </span>
            <span className="pill-text">{t("header.needs_you", countOptions(count, i18n.language))}</span>
          </a>
        ) : (
          <span className="pill">{t("header.all_clear")}</span>
        )}
        {phone ? (
          <button
            ref={avatar}
            type="button"
            className="button button-quiet"
            aria-label={t("account.menu")}
            aria-haspopup="dialog"
            aria-expanded={sheet}
            onClick={() => setSheet(true)}
          >
            {initial}
          </button>
        ) : (
          <Menu openOn={ACCOUNT_EVENT} label={t("account.menu")} button={initial} triggerRef={menuButton}>
            {accountBody}
          </Menu>
        )}
      </div>
      {phone && sheet && (
        <Modal
          variant="sheet"
          title={<bdi>{me.display_name || me.username}</bdi>}
          className="account-sheet"
          onClose={() => setSheet(false)}
          returnFocus={avatar}
        >
          <div className="account-sheet-body" role="group" aria-label={t("account.menu")}>
            {accountBody(() => setSheet(false))}
          </div>
        </Modal>
      )}
      {appearance && (
        <Appearance
          theme={theme}
          palette={palette}
          comic={comic}
          halo={halo}
          onTheme={changeTheme}
          onPalette={changePalette}
          onComic={changeComic}
          onHalo={changeHalo}
          failed={unsaved}
          onRetry={retry}
          onClose={closeAppearance}
          returnFocus={appearanceBack}
        />
      )}
    </header>
  );
}
