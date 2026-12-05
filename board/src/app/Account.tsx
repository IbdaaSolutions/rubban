import { createContext, useContext, useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { useTranslation } from "react-i18next";

import { api, type Me } from "../api";
import { Icon, type IconName } from "../components/Icon";
import { Menu } from "../components/Menu";
import { Modal } from "../components/Modal";
import { countOptions } from "../components/numbers";
import { locales, setLanguage } from "../i18n";
import { Appearance } from "./Appearance";
import { APPEARANCE_EVENT, openAppearance } from "./appearanceStore";
import { Connection, PlanWindows, useAbout, Versions } from "./BoardFacts";
import { openConsole, useConsoleOffered, useConsoleUnavailable } from "./consoleStore";
import { useFoldedHead } from "./layout";
import { useLive } from "./live";
import { useNeedsYouCount } from "./needsCount";
import { prefWriter, type Field } from "./prefs";
import { href, newProjectHref, type Route } from "./router";
import { setDrawerOpen } from "./viewPrefs";
import { applyComic, applyHalo, applyPalette, applyTheme, knownPalette, type Palette, type Theme } from "./theme";

// 016: who is signed in, and every place and setting that had a bar of its own: the sidebar foot's
// menu (a bottom sheet where the sidebar is a drawer). Language, theme and the rest stay this
// user's, saved on their account (FR-095, 010). 014: how the board looks is chosen in the Appearance
// dialog, which this provider holds at every width with the choices and their saving (FR-013), so
// the palette opens it whether or not the sidebar is on screen. The tab's title carries the count.

interface Account {
  me: Me;
  unsaved: ReadonlySet<Field>;
  summary: string;
  changeLanguage: (code: string) => Promise<void>;
}

const AccountContext = createContext<Account | null>(null);

export function AccountProvider({ me, children }: { me: Me; children: ReactNode }) {
  const { t, i18n } = useTranslation();
  const [theme, setTheme] = useState<Theme>(me.theme);
  const [palette, setPalette] = useState<Palette>(() => knownPalette(me.palette));
  const [comic, setComic] = useState(() => me.comic === true);
  const [halo, setHalo] = useState(() => me.halo !== false);
  const [appearance, setAppearance] = useState(false);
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
  // One count for the tab title and the sidebar's, every project's (010 FR-014); offline nothing is
  // counted (akhiq T090 cycles 5-6).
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
    appearanceBack.current = from && from !== document.body && from.isConnected ? from : document.querySelector<HTMLElement>(".sidebar-foot .menu > .button, .sidebar-foot > .button, main");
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

  return (
    <AccountContext.Provider value={{ me, unsaved, summary, changeLanguage }}>
      {children}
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
    </AccountContext.Provider>
  );
}

function useAccount(): Account {
  const account = useContext(AccountContext);
  if (!account) throw new Error("useAccount outside AccountProvider");
  return account;
}

/** The foot's button and what it opens: who I am stays visible while several people use a board. */
export function AccountMenu({ route }: { route: Route }) {
  const { t } = useTranslation();
  const { me } = useAccount();
  const sheetMode = useFoldedHead();
  const [sheet, setSheet] = useState(false);
  const avatar = useRef<HTMLButtonElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null); // the desktop menu's, for focus to return to
  const who = me.display_name || me.username;
  const face = (
    <span className="account-face">
      <span className="avatar" aria-hidden="true">
        {(Array.from(who)[0] ?? "").toUpperCase()}
      </span>
      <bdi className="account-name" aria-hidden="true">
        {who}
      </bdi>
      <Icon name="settings" size={16} />
    </span>
  );
  if (!sheetMode)
    return (
      <Menu label={t("account.menu")} button={face} triggerRef={menuButton} align="start" placement="up" className="account-menu">
        {(close) => <AccountBody route={route} close={close} from={menuButton} />}
      </Menu>
    );
  return (
    <>
      <button
        ref={avatar}
        type="button"
        className="button button-quiet touch-target"
        aria-label={t("account.menu")}
        aria-haspopup="dialog"
        aria-expanded={sheet}
        onClick={() => setSheet(true)}
      >
        {face}
      </button>
      {sheet && (
        <Modal variant="sheet" title={<bdi>{who}</bdi>} className="account-sheet" onClose={() => setSheet(false)} returnFocus={avatar}>
          <div className="account-sheet-body" role="group" aria-label={t("account.menu")}>
            <AccountBody route={route} close={() => setSheet(false)} from={avatar} sheet />
          </div>
        </Modal>
      )}
    </>
  );
}

function AccountBody({ route, close, from, sheet = false }: { route: Route; close: () => void; from: RefObject<HTMLElement | null>; sheet?: boolean }) {
  const { t, i18n } = useTranslation();
  const { me, unsaved, summary, changeLanguage } = useAccount();
  const { project, projects } = useLive();
  const about = useAbout();
  const consoleOffered = useConsoleOffered();
  const consoleMissing = useConsoleUnavailable();
  const here = project ?? projects?.[0]?.project ?? null;
  const place = (icon: IconName, label: string, to: string, current: boolean) => (
    <a className="menu-item menu-place" href={to} aria-current={current ? "page" : undefined} onClick={close}>
      <Icon name={icon} size={18} />
      <span>{label}</span>
    </a>
  );
  return (
    <>
      {!sheet && (
        <p className="menu-title">
          <bdi>{me.display_name || me.username}</bdi>
        </p>
      )}
      {place("search", t("inav.search"), "/-/search", route.name === "search")}
      {place("usage", t("inav.usage"), "/-/usage", route.name === "usage")}
      <PlanWindows />
      {here && place("team", t("agents.title"), href({ name: "manage_agents", project: here }), route.name === "manage_agents")}
      {me.is_owner && here && place("settings", t("settings_project.title"), href({ name: "settings", project: here }), route.name === "settings")}
      <hr className="menu-rule" />
      <label className="field">
        <span>{t("settings.language")}</span>
        <select id="lang" className="select" value={i18n.language} onChange={(e) => void changeLanguage(e.target.value)}>
          {locales().map((l) => (
            <option key={l.code} value={l.code} lang={l.code} dir={l.dir}>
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
          {place("projects", t("inav.projects"), "/-/spaces", route.name === "spaces")}
          {place("new", t("home.add_project"), newProjectHref, route.name === "new_project")}
          {place("users", t("users.title"), "/-/users", route.name === "users")}
          {place("check_passing", t("readiness.title"), href({ name: "readiness" }), route.name === "readiness")}
          {place("settings", t("server.title"), href({ name: "server" }), route.name === "server")}
          {place("flag", t("danger.title"), href({ name: "danger" }), route.name === "danger")}
        </>
      )}
      {consoleOffered && <hr className="menu-rule" />}
      {consoleOffered && (
        <button
          type="button"
          className="menu-item menu-place"
          onClick={() => {
            const back = from.current;
            close();
            setDrawerOpen(false); // the console takes the screen: nothing to come back to beneath it
            // After the menu has given focus back to its button, so the console's Close takes it.
            window.setTimeout(() => openConsole(back), 0);
          }}
        >
          <Icon name="shell" size={18} />
          <span>{t("console.title")}</span>
          {consoleMissing && <span className="entry-note">{t("console.unavailable_short")}</span>}
        </button>
      )}
      <hr className="menu-rule" />
      <div className="menu-facts" aria-label={t("footer.versions")} role="group">
        <Connection />
        <Versions about={about} />
      </div>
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
}
