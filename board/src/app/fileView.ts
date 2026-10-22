import { useSyncExternalStore } from "react";

import type { FileMark, FileRef } from "../api";

// The file a reply named that is open now (004 US4), one for the whole board: beside a thread at
// wide widths the live session pane shows it (its `file` mode); elsewhere it opens over the
// board, a drawer from 768px and a full-screen sheet on a phone. Closing it puts focus back on
// the chip that opened it. Moving to another place closes it.
export interface OpenFile {
  conversation: string;
  file: FileRef;
  /** 007 (research W9.8): one version from the Files tool. Every request names it (``v``), so a
   *  file changed since is refused (409 stale_version) and nothing else is shown in its place. */
  version?: OpenVersion | null;
  /** 007 US1: notes may be pinned on it (the notes tool is on), sent to this thread's session. */
  notes?: { project: string | null; thread: string } | null;
}

export interface OpenVersion {
  id: string;
  v: string;
  n: number;
  of: number;
  mark: FileMark | null;
}

const listeners = new Set<() => void>();
let current: OpenFile | null = null;
let opener: HTMLElement | null = null;

function notify(): void {
  for (const l of listeners) l();
}

export function openFile(file: OpenFile): void {
  if (current === null) opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  current = file;
  notify();
}

/** Back to what was there before; focus returns to the opener unless ``restore`` is false. */
export function closeFile(restore = true): void {
  if (current === null) return;
  current = null;
  const back = opener;
  opener = null;
  notify();
  // After the viewer has gone: a modal sheet keeps focus inside it while it is open.
  if (restore && back) window.setTimeout(() => back.isConnected && back.focus(), 0);
}

export function useOpenFile(): OpenFile | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
    () => null,
  );
}

/** The file's own name: the last part of where it is. */
export function fileName(file: FileRef): string {
  const parts = file.rel.split("/").filter(Boolean);
  return parts.at(-1) ?? file.rel;
}
