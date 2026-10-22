import { useEffect, useState, useSyncExternalStore } from "react";

import { api, TOOL_NAMES, type CardData, type FileNote, type NoteKind, type WorkbenchFile } from "../api";
import { useLive } from "./live";

// 007: the workbench tool open now (research W1, contracts/board-ui.md), one for the whole board,
// as 004's open file: beside a thread at wide widths the context pane shows it (its tool mode);
// elsewhere it opens over the board, a drawer from 768px and a full-screen sheet on a phone.
// Closing it puts focus back on what opened it. Moving to another place closes it. PRs & CI,
// Memory and Partner are a member's (their routes name a member), so never the lead's.
export type ToolMode = "files" | "prs" | "memory" | "partner";

export interface OpenTool {
  tool: ToolMode;
  project: string | null;
  thread: string;
}

const listeners = new Set<() => void>();
let current: OpenTool | null = null;
let opener: HTMLElement | null = null;

function notify(): void {
  for (const l of listeners) l();
}

export function openTool(tool: OpenTool): void {
  if (current === null) opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  current = tool;
  notify();
}

/** Back to what was there before; focus returns to the opener unless ``restore`` is false. */
export function closeTool(restore = true): void {
  if (current === null) return;
  current = null;
  const back = opener;
  opener = null;
  notify();
  if (restore && back) window.setTimeout(() => back.isConnected && back.focus(), 0);
}

export function useOpenTool(): OpenTool | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
    () => null,
  );
}

/** Whether ``name`` is on in ``tools``, the project's enabled tool list (useProjectTools). */
export function toolOn(tools: readonly string[] | null | undefined, name: string): boolean {
  return tools?.includes(name) === true;
}

export const ROOM_THREAD = "room"; // as live.ts's ROOM: the lead's thread, never a member

/** The workbench tools a thread's toolbar (or a phone's ⋯ menu) offers, in 005's order (Files,
 *  PRs & CI, Memory, Partner): each only while it is on for the project (``tools``, the project's,
 *  so a stopped session keeps Files, PRs & CI and Memory). PRs & CI, Memory and Partner are a
 *  member's, never the lead's. Partner is the owner's alone (research W9.4) and needs the web
 *  terminal its shell opens in, which only a running session's card offers. */
export function toolsFor(tools: readonly string[] | null | undefined, card: CardData | null, thread: string, owner: boolean): ToolMode[] {
  const out: ToolMode[] = [];
  if (toolOn(tools, "files")) out.push("files");
  if (thread === ROOM_THREAD) return out;
  if (toolOn(tools, "prs")) out.push("prs");
  if (toolOn(tools, "memory")) out.push("memory");
  if (owner && toolOn(tools, "partner") && card?.terminal_available === true) out.push("partner");
  return out;
}

/** The workbench tools on for ``project`` (null: the project shown). Every card carries the
 *  project's list, so while any session of the shown project runs it is read live from the cards;
 *  with none running (or for another project) it is read from the project's settings, again on
 *  every project summary. Until known: none (nothing is offered that may be off). */
export function useProjectTools(project: string | null): readonly string[] {
  const live = useLive();
  const which = project ?? live.project;
  const shown = which !== null && which === live.project;
  const fromCards = shown ? (live.cards?.find((c) => Array.isArray(c.tools))?.tools ?? null) : null;
  const [fetched, setFetched] = useState<{ project: string; tools: string[] } | null>(null);
  const need = which !== null && fromCards === null;
  useEffect(() => {
    if (!need || which === null) return;
    let on = true;
    api.project(which).then(
      (d) => on && setFetched({ project: which, tools: TOOL_NAMES.filter((n) => d.tools?.[n] === true) }),
      () => on && setFetched({ project: which, tools: [] }),
    );
    return () => {
      on = false;
    };
  }, [need, which, live.summaryRevision]);
  if (fromCards !== null) return fromCards;
  return fetched !== null && fetched.project === which ? fetched.tools : NONE;
}

const NONE: readonly string[] = [];

/** The PRs & CI pane reads again at most once a minute, and only while it is open (research W4):
 *  the service keeps gh's answer for as long, so a sooner read would show the same. */
export const PRS_POLL_MS = 60_000;

/** A link the board opens (PRs & CI): https only; anything else is shown, not linked. */
export function safeLink(url: string | null | undefined): string | null {
  if (typeof url !== "string") return null;
  try {
    return new URL(url).protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}

/** Seconds from ``iso`` to ``now`` (never below zero), or null when ``iso`` is missing or not a
 *  time: an age is shown only when it is known (Constitution V). */
export function ageSeconds(iso: string | null | undefined, now: Date): number | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  return Number.isNaN(at) ? null : Math.max(0, (now.getTime() - at) / 1000);
}

/** Which kind of pin a file takes (research W3): a place on an image or a video frame, a line of
 *  text, or a PDF page; null for what notes are not placed on (audio, anything else). */
export function pinKind(kind: WorkbenchFile["kind"]): Extract<NoteKind, "image" | "video" | "text" | "pdf"> | null {
  return kind === "image" || kind === "video" || kind === "text" || kind === "pdf" ? kind : null;
}

/** A tap at (clientX, clientY) on a box, as percentages of it from its left and top edges, kept
 *  inside 0–100. The media is never mirrored, so these are physical, whatever the page direction. */
export function pinAt(rect: { left: number; top: number; width: number; height: number }, x: number, y: number): { x_pct: number; y_pct: number } {
  const pct = (v: number, start: number, size: number) => (size > 0 ? clampPct(((v - start) / size) * 100) : 50);
  return { x_pct: pct(x, rect.left, rect.width), y_pct: pct(y, rect.top, rect.height) };
}

export function clampPct(v: number): number {
  return Math.round(Math.min(100, Math.max(0, v)) * 10) / 10;
}

const NUDGE = 2; // percent per arrow key press; with Shift, five times as far

/** A pin moved by an arrow key (keyboard placement). Left and right are physical, as the media
 *  is; null for any other key. */
export function nudge(at: { x_pct: number; y_pct: number }, key: string, shift = false): { x_pct: number; y_pct: number } | null {
  const step = shift ? NUDGE * 5 : NUDGE;
  const move: Record<string, [number, number]> = {
    ArrowLeft: [-step, 0],
    ArrowRight: [step, 0],
    ArrowUp: [0, -step],
    ArrowDown: [0, step],
  };
  const d = move[key];
  if (!d) return null;
  return { x_pct: clampPct(at.x_pct + d[0]), y_pct: clampPct(at.y_pct + d[1]) };
}

/** A video note shows on the frame while playback is within this of its time. */
export const VIDEO_PIN_WINDOW_MS = 1500;

/** The notes whose pins show now: every one, except on a video, only those near its time. */
export function pinsShown(notes: readonly FileNote[], kind: NoteKind, nowMs: number): FileNote[] {
  if (kind === "pdf") return [];
  if (kind !== "video") return [...notes];
  return notes.filter((n) => n.t_ms !== null && Math.abs(n.t_ms - nowMs) <= VIDEO_PIN_WINDOW_MS);
}

/** Notes of one version not yet sent: what a Send would type. */
export function unsentCount(notes: readonly FileNote[]): number {
  return notes.filter((n) => n.state === "unsent").length;
}

/** A video time as m:ss (h:mm:ss from an hour), as the service writes it on the wire. Digits are
 *  formatted for the reader's locale. */
export function clockText(tMs: number, locale: string): string {
  const sec = Math.floor(tMs / 1000);
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const two = new Intl.NumberFormat(locale, { minimumIntegerDigits: 2, useGrouping: false });
  const one = new Intl.NumberFormat(locale, { useGrouping: false });
  return h ? `${one.format(h)}:${two.format(m)}:${two.format(s)}` : `${one.format(m)}:${two.format(s)}`;
}
