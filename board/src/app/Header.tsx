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
import { openConsole, useConsoleOffered, useConsoleUnavailable } from "./consoleStore";
import { ProjectSwitcher } from "./ProjectSwitcher";
import { prefWriter } from "./prefs";
import { go, itemHref, projectHref } from "./router";
import { railHidden } from "./viewPrefs";
import { applyComic, applyPalette, applyTheme, knownPalette, PALETTES, type Palette, type Theme } from "./theme";

const ACCOUNT_EVENT = "rubban:account-menu"; // IconNav's and More's Settings (005)

/** 010 FR-005: the palettes as swatch buttons. The chosen one is pressed (aria-pressed) and
 *  carries a check, so it never reads by colour alone; the name is always written. */
export function PaletteSwatches({ value, onChange }: { value: Palette; onChange: (p: Palette) => void }) {
  const { t } = useTranslation();
  return (
    <fieldset className="swatches">
      <legend>{t("settings.colours")}</legend>
      <div className="swatch-row">
        {PALETTES.map((p) => (
          <button
            key={p}
            type="button"
            className="swatch"
            data-swatch={p}
            aria-pressed={value === p}
            onClick={() => onChange(p)}
          >
            <span className="swatch-chip" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
            <span className="swatch-name">{t(`settings.colours_${p}`)}</span>
            <span className="swatch-check">
              <Icon name="check" size={16} />
            </span>
          </button>
        ))}
      </div>
    </fieldset>
  );
}

/** Comic style (comic.css), under the swatches: one tick box, any palette. Its state is the
 *  checkbox's own, written beside it, never a colour. */
export function ComicStyle({ value, onChange }: { value: boolean; onChange: (on: boolean) => void }) {
  const { t } = useTranslation();
  return (
    <label className="choice comic-style">
      <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />
      <span>
        <strong>{t("settings.comic_style")}</strong>
        <span className="choice-hint">{t("settings.comic_style_note")}</span>
      </span>
    </label>
  );
}

// One compact row (FR-095, SC-011): the name (Home), the project switcher, how many sessions
// need you across every project (010 FR-014: the Needs you tab's count), the connection, and
// an account menu holding every setting. On a phone the account menu opens as a bottom sheet
// (010 FR-015).
export function Header({ me, rail }: { me: Me; /** The conversations pane: shown, hidden, or not offered here. */ rail?: boolean }) {
  const { t, i18n } = useTranslation();
  const { online, projects } = useLive();
  const phone = useLayout() === "phone";
  const [theme, setTheme] = useState<Theme>(me.theme);
  const [palette, setPalette] = useState<Palette>(() => knownPalette(me.palette));
  const [comic, setComic] = useState(() => me.comic === true);
  const [sheet, setSheet] = useState(false);
  const avatar = useRef<HTMLButtonElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null); // the desktop menu's, for focus to return to
  // A choice that was not saved says so: it applies now, but would be lost on the next visit.
  const [unsaved, setUnsaved] = useState(false);
  // One write at a time, the newest choice last (010 review): see prefs.ts.
  const [writer] = useState(() => prefWriter((change) => api.updateMe(change), (saved) => setUnsaved(!saved)));
  const save = (change: { theme?: Theme; locale?: string; palette?: Palette; comic?: boolean }) => writer.write(change);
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
  const changeComic = (on: boolean) => {
    setComic(applyComic(on));
    save({ comic: on });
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
      setUnsaved(true); // the language could not load: it neither applies nor is saved
      return;
    }
    save({ locale: code });
  };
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
      <PaletteSwatches value={palette} onChange={changePalette} />
      <ComicStyle value={comic} onChange={changeComic} />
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
            go({ name: "danger" });
          }}
        >
          {t("danger.title")}
        </button>
      )}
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
    </header>
  );
}
