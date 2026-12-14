import { useCallback, useId, useState, useSyncExternalStore, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { BackLink } from "../components/BackLink";
import { Icon } from "../components/Icon";
import { SettingsFrame } from "../components/SettingsFrame";
import { useLook, type Look } from "./Account";
import {
  applyColumnWidth,
  applyConversationWidth,
  applyDensity,
  applyMessageStyle,
  applyMotion,
  applyTextSize,
  columnWidth,
  conversationWidth,
  density,
  messageStyle,
  motion,
  resetLayout,
  textSize,
} from "./deviceLook";
import { useLayout } from "./layout";
import type { Field } from "./prefs";
import { OPACITY_MAX, OPACITY_MIN, OPACITY_STEP, setTerminalOpacity, useTerminalOpacity } from "./terminalOpacity";
import { PALETTES, type Palette } from "./theme";

// 019 US1: how the board looks, on a settings page of its own (/-/appearance) in the shared frame
// (014 FR-010 to FR-014 kept). The account's choices and their saving come from Account.tsx
// (useLook); this device's (message style, text size, density, conversation and column width,
// motion, terminal opacity, pane sizes) from deviceLook.ts and terminalOpacity.ts. Every choice
// applies at once. In FR-002's order: Theme (with a live preview), Colours, Style, Effects, Message
// style, Text size, Density, Conversation width (with Column width), Motion, the Terminal window and
// Layout, and what could not be saved with Try again.

/** What the system asks for now, kept current (as layout.ts reads its own queries). */
function useMedia(query: string): boolean {
  const subscribe = useCallback(
    (notify: () => void) => {
      if (typeof window === "undefined" || !window.matchMedia) return () => undefined;
      const q = window.matchMedia(query);
      q.addEventListener("change", notify);
      return () => q.removeEventListener("change", notify);
    },
    [query],
  );
  return useSyncExternalStore(
    subscribe,
    () => typeof window !== "undefined" && !!window.matchMedia && window.matchMedia(query).matches,
    () => false,
  );
}

/** 010 FR-005: the palettes as swatch buttons. The chosen one is pressed (aria-pressed) and
 *  carries a check, so it never reads by colour alone; the name is always written. */
export function PaletteSwatches({ value, onChange }: { value: Palette; onChange: (p: Palette) => void }) {
  const { t } = useTranslation();
  return (
    <fieldset className="swatches">
      <legend className="visually-hidden">{t("settings.colours")}</legend>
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

// 014: the board's style (comic.css), for the whole board: Plain or Comic style. Each option a
// radio with its name and note, never a colour.
const STYLES = [
  ["plain", "settings.style_plain", null],
  ["comic", "settings.comic_style", "settings.comic_style_note"],
] as const;

export function StyleChoice({ comic, onChange }: { comic: boolean; onChange: (comic: boolean) => void }) {
  const { t } = useTranslation();
  const name = useId();
  return (
    <fieldset className="appearance-effects">
      <legend className="visually-hidden">{t("settings.style")}</legend>
      {STYLES.map(([v, label, note]) => (
        <label key={v} className="choice">
          <input type="radio" name={name} value={v} checked={comic === (v === "comic")} onChange={() => onChange(v === "comic")} />
          <span>
            <strong>{t(label)}</strong>
            {note && <span className="choice-hint">{t(note)}</span>}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

/** 014 US4: the cloud halo (halo.css), for what floats, whatever the style. A line says when the
 *  system keeps it from being drawn as chosen (FR-012b): hidden for more contrast, still for less
 *  motion. The box stays editable in every case. */
function HaloEffect({ value, onChange }: { value: boolean; onChange: (on: boolean) => void }) {
  const { t } = useTranslation();
  const contrast = useMedia("(prefers-contrast: more)");
  const forced = useMedia("(forced-colors: active)");
  const still = useMedia("(prefers-reduced-motion: reduce)") || motion.use() === "reduce";
  const why = contrast || forced ? "settings.halo_hidden_contrast" : still ? "settings.halo_still_motion" : null;
  return (
    <fieldset className="appearance-effects">
      <legend className="visually-hidden">{t("settings.effects")}</legend>
      <label className="choice">
        <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />
        <span>
          <strong>{t("settings.halo")}</strong>
          <span className="choice-hint">{t("settings.halo_note")}</span>
          {why && <span className="choice-hint choice-why">{t(why)}</span>}
        </span>
      </label>
    </fieldset>
  );
}

/** 014: the floating terminal's opacity on this device (terminalOpacity.ts), a native range. */
function TerminalOpacity() {
  const { t, i18n } = useTranslation();
  const value = useTerminalOpacity();
  const id = useId();
  const noteId = useId();
  const shown = new Intl.NumberFormat(i18n.language, { style: "percent" }).format(value / 100);
  return (
    <fieldset className="appearance-terminal">
      <legend className="visually-hidden">{t("settings.terminal_window")}</legend>
      <div className="range-field">
        <label htmlFor={id}>{t("settings.terminal_opacity")}</label>
        {/* Seen beside the name; the slider itself says it (aria-valuetext). */}
        <span className="range-value" aria-hidden="true">
          <bdi>{shown}</bdi>
        </span>
      </div>
      <input
        id={id}
        className="range"
        type="range"
        min={OPACITY_MIN}
        max={OPACITY_MAX}
        step={OPACITY_STEP}
        value={value}
        aria-valuetext={shown}
        aria-describedby={noteId}
        onChange={(e) => setTerminalOpacity(Number(e.target.value))}
      />
      <p id={noteId} className="choice-hint">
        {t("settings.terminal_opacity_note")}
      </p>
    </fieldset>
  );
}

// The name of the group each preference belongs to, for "Not saved: …" (FR-013).
const GROUP: Record<Field, string> = {
  locale: "settings.language",
  theme: "settings.theme",
  palette: "settings.colours",
  comic: "settings.style",
  halo: "settings.effects",
};

interface DeviceStore<T extends string> {
  use(): T;
  set(v: T): void;
}

/** 019: one of this device's choices (deviceLook.ts): drawn at once, remembered in this browser. With
 *  notes, a list of choices (each with its hint); without, a segmented row of short names. */
function DeviceChoice<T extends string>({
  store,
  apply,
  values,
  legend,
  label,
  notes,
}: {
  store: DeviceStore<T>;
  apply: (v: T) => void;
  values: readonly T[];
  legend: string;
  label: (v: T) => string;
  notes?: (v: T) => string;
}) {
  const { t } = useTranslation();
  const value = store.use();
  const name = useId();
  const choose = (v: T) => {
    store.set(v);
    apply(v);
  };
  return (
    <fieldset className={notes ? "appearance-effects" : "segmented"}>
      <legend className="visually-hidden">{t(legend)}</legend>
      {values.map((v) => (
        <label key={v} className={notes ? "choice" : "segment"}>
          <input type="radio" name={name} value={v} checked={value === v} onChange={() => choose(v)} />
          {notes ? (
            <span>
              <strong>{t(label(v))}</strong>
              <span className="choice-hint">{t(notes(v))}</span>
            </span>
          ) : (
            <span>{t(label(v))}</span>
          )}
        </label>
      ))}
    </fieldset>
  );
}

/** 019 US6: the sidebar's width and every Both split back to their defaults, said so (Principle V). */
function ResetLayout({ user }: { user: string }) {
  const { t } = useTranslation();
  const [done, setDone] = useState(0); // presses: a second press is announced again
  return (
    <div className="appearance-reset">
      <p className="choice-hint">{t("settings.layout_reset_note")}</p>
      <button
        type="button"
        className="button"
        onClick={() => {
          resetLayout(user);
          setDone((n) => n + 1);
        }}
      >
        {t("settings.layout_reset")}
      </button>
      <p role="status" aria-live="polite">
        {done > 0 && <span key={done}>{t("settings.layout_reset_done")}</span>}
      </p>
    </div>
  );
}

const SECTIONS = [
  { anchor: "look-theme", title: "settings.theme" },
  { anchor: "look-colours", title: "settings.colours" },
  { anchor: "look-style", title: "settings.style" },
  { anchor: "look-effects", title: "settings.effects" },
  { anchor: "look-messages", title: "settings.message_style" },
  { anchor: "look-text", title: "settings.text_size" },
  { anchor: "look-density", title: "settings.density" },
  { anchor: "look-conversation", title: "settings.conversation_width" },
  { anchor: "look-motion", title: "settings.motion" },
  { anchor: "look-terminal", title: "settings.terminal_window" },
  { anchor: "look-layout", title: "settings.layout" },
] as const;

function Card({ anchor, titleKey, children }: { anchor: string; titleKey: string; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <section id={anchor} tabIndex={-1} className="settings-section frame-card appearance-card" aria-labelledby={`${anchor}-title`}>
      <h2 id={`${anchor}-title`}>{t(titleKey)}</h2>
      {children}
    </section>
  );
}

export function Appearance({ user }: { user: string }) {
  return <AppearanceView {...useLook()} user={user} />;
}

/** The page itself, over the account's look (a test gives its own). */
export function AppearanceView({ theme, palette, comic, halo, onTheme, onPalette, onComic, onHalo, failed, onRetry, user }: Look & { user: string }) {
  const { t, i18n } = useTranslation();
  const dark = useMedia("(prefers-color-scheme: dark)");
  const phone = useLayout() === "phone"; // a phone's terminal is always the solid full sheet
  const themeName = useId();
  const groups = [...new Set([...failed].map((f) => t(GROUP[f])))];
  const what = new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(groups);
  // A phone has no resize handles and its terminal is always the solid sheet: no Terminal window, no Layout.
  const sections = phone ? SECTIONS.filter((s) => s.anchor !== "look-terminal" && s.anchor !== "look-layout") : SECTIONS;
  const centred = conversationWidth.use() === "centred";
  return (
    <SettingsFrame
      titleId="appearance-title"
      title={t("settings.appearance")}
      lede={t("settings.appearance_lede")}
      back={<BackLink />}
      sections={sections}
      className="appearance-page"
      head={
        // The status is always there, so what it says when a save fails is announced.
        <div className="appearance-unsaved">
          <p role="status">{failed.size > 0 ? t("settings.not_saved_what", { what }) : null}</p>
          {failed.size > 0 && (
            <button type="button" className="button" onClick={onRetry}>
              {t("wizard.try_again")}
            </button>
          )}
        </div>
      }
    >
      <Card anchor="look-theme" titleKey="settings.theme">
        {/* FR-012a: drawn in the current mode, palette and effects, so it changes as they do. */}
        <div className="appearance-preview" role="group" aria-label={t("settings.preview")}>
          <div className="appearance-samples">
            <div className="appearance-sample" data-halo-tone="tool" data-halo-size="sm">
              <p className="action-title">{t("palette.title")}</p>
              <p className="action-body">{t("settings.preview_tool_body")}</p>
            </div>
            <div className="action-card action-waiting appearance-sample" data-halo-tone="needs" data-halo-size="sm">
              <p className="action-title">{t("nav.needs_you")}</p>
              <p className="action-body">{t("settings.preview_needs_body")}</p>
            </div>
          </div>
        </div>
        <fieldset className="segmented">
          <legend className="visually-hidden">{t("settings.theme")}</legend>
          {(["system", "light", "dark"] as const).map((v) => (
            <label key={v} className="segment">
              <input type="radio" name={themeName} value={v} checked={theme === v} onChange={() => onTheme(v)} />
              <span>
                {v === "system"
                  ? t(dark ? "settings.theme_system_now_dark" : "settings.theme_system_now_light")
                  : t(`settings.theme_${v}`)}
              </span>
            </label>
          ))}
        </fieldset>
      </Card>
      <Card anchor="look-colours" titleKey="settings.colours">
        <PaletteSwatches value={palette} onChange={onPalette} />
      </Card>
      <Card anchor="look-style" titleKey="settings.style">
        <StyleChoice comic={comic} onChange={onComic} />
      </Card>
      <Card anchor="look-effects" titleKey="settings.effects">
        <HaloEffect value={halo} onChange={onHalo} />
      </Card>
      <Card anchor="look-messages" titleKey="settings.message_style">
        <DeviceChoice
          store={messageStyle}
          apply={applyMessageStyle}
          values={["bubbles", "plain"]}
          legend="settings.message_style"
          label={(v) => `settings.messages_${v}`}
          notes={(v) => `settings.messages_${v}_note`}
        />
      </Card>
      <Card anchor="look-text" titleKey="settings.text_size">
        <DeviceChoice
          store={textSize}
          apply={applyTextSize}
          values={["small", "default", "large", "larger"]}
          legend="settings.text_size"
          label={(v) => `settings.text_${v}`}
        />
        <p className="choice-hint">{t("settings.text_size_note")}</p>
      </Card>
      <Card anchor="look-density" titleKey="settings.density">
        <DeviceChoice
          store={density}
          apply={applyDensity}
          values={["comfortable", "compact"]}
          legend="settings.density"
          label={(v) => `settings.density_${v}`}
          notes={(v) => `settings.density_${v}_note`}
        />
      </Card>
      <Card anchor="look-conversation" titleKey="settings.conversation_width">
        <DeviceChoice
          store={conversationWidth}
          apply={applyConversationWidth}
          values={["centred", "full"]}
          legend="settings.conversation_width"
          label={(v) => `settings.conversation_${v}`}
          notes={(v) => `settings.conversation_${v}_note`}
        />
        {centred && (
          <div className="appearance-sub">
            <h3 id="look-column-title">{t("settings.column_width")}</h3>
            <DeviceChoice
              store={columnWidth}
              apply={applyColumnWidth}
              values={["narrow", "default", "wide"]}
              legend="settings.column_width"
              label={(v) => `settings.column_${v}`}
            />
          </div>
        )}
      </Card>
      <Card anchor="look-motion" titleKey="settings.motion">
        <DeviceChoice
          store={motion}
          apply={applyMotion}
          values={["system", "reduce"]}
          legend="settings.motion"
          label={(v) => `settings.motion_${v}`}
          notes={(v) => `settings.motion_${v}_note`}
        />
      </Card>
      {!phone && (
        <Card anchor="look-terminal" titleKey="settings.terminal_window">
          <TerminalOpacity />
        </Card>
      )}
      {!phone && (
        <Card anchor="look-layout" titleKey="settings.layout">
          <ResetLayout user={user} />
        </Card>
      )}
    </SettingsFrame>
  );
}
