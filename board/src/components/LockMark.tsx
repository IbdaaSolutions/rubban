import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";

import type { SessionLock } from "../api";
import { Icon } from "./Icon";
import { Ltr, slot, withIslands } from "./Ltr";
import { messageTime } from "./time";

// A conversation locked from the board (006 US5, FR-008): who locked it and when, as Rubban
// recorded it (Constitution V), never a guess. The mark is a glyph with the word for screen
// readers, never a colour alone (XII); the line says who and when in the reader's own sentence.

/** A board user's name as text (for titles and accessible names): "Someone" when the service
 * could not name them, the removed wording for a removed user. */
export function userText(t: TFunction, name: string | null | undefined, removed = false): string {
  if (!name) return t("room.someone");
  return removed ? t("room.removed_user", { name }) : name;
}

/** The same, shown: the name itself as an LTR island inside the sentence. */
export function UserName({ name, removed = false }: { name: string | null | undefined; removed?: boolean }) {
  const { t } = useTranslation();
  if (!name) return <>{t("room.someone")}</>;
  if (!removed) return <Ltr value={name} />;
  return <>{withIslands(t("room.removed_user", { name: slot("name") }), { name: <Ltr value={name} /> })}</>;
}

/** "Locked from the board by {{user}} at {{time}}": as text, and as shown (the user an island). */
export function useLockLine(lock: SessionLock | null): { text: string; node: ReactNode } | null {
  const { t, i18n } = useTranslation();
  if (!lock) return null;
  const time = messageTime(lock.at, i18n.language);
  const removed = lock.by_removed ?? false;
  return {
    text: t("lock.by", { user: userText(t, lock.by, removed), time }),
    node: withIslands(t("lock.by", { user: slot("user"), time }), { user: <UserName name={lock.by} removed={removed} /> }),
  };
}

/** The lock glyph on a row, tile or tab: "Locked" to screen readers, who and when on hover. */
export function LockMark({ lock }: { lock: SessionLock | null }) {
  const { t } = useTranslation();
  const line = useLockLine(lock);
  if (!line) return null;
  return (
    <span className="lock-mark" title={line.text}>
      <Icon name="lock" size={14} />
      <span className="visually-hidden">{t("lock.mark")}</span>
    </span>
  );
}

/** The lock line where controls are off because of it: their ``aria-describedby`` points at ``id``.
 * ``children`` follow it (the composer's Unlock). */
export function LockLine({ lock, id, className = "", children }: { lock: SessionLock | null; id?: string; className?: string; children?: ReactNode }) {
  const line = useLockLine(lock);
  if (!line) return null;
  return (
    <p className={`lock-line ${className}`.trim()}>
      <Icon name="lock" size={16} />
      <span id={id}>{line.node}</span>
      {children}
    </p>
  );
}
