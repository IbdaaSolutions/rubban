import { useTranslation } from "react-i18next";

import type { SharedFolder } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { dismissShared, useSharedDismissed } from "./sharedDismissed";

// 011 FR-023, FR-024: this thread's folder holds other running threads (other conversations, or
// the same member alongside). Said in the roster row (compact) and above the message box (full,
// before anything is sent). "caution" when more than one of them may change files. Whether each
// may change files is only what Rubban observed (read-only, changing files now, may change files,
// unknown), each said as a word with an icon, never by colour alone. Nothing is blocked by it. It
// may be dismissed per thread on this device, until the situation changes (sharedDismissed.ts).

const WRITE_KEYS = {
  read_only: "shared.write.read_only",
  changing_now: "shared.write.changing_now",
  may_change: "shared.write.may_change",
  unknown: "shared.write.unknown",
} as const;

/** `thread`: the conversation the warning is about, for dismissing it there (per device). */
export function SharedFolderNote({ folder, variant, thread }: { folder: SharedFolder; variant: "compact" | "full"; thread: string | null }) {
  const { t, i18n } = useTranslation();
  const dismissed = useSharedDismissed(thread, folder);
  if (dismissed) return null;
  const caution = folder.level === "caution";
  const refs = new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(
    folder.others.map((o) => o.ref ?? o.title ?? o.agent ?? "").filter(Boolean),
  );
  const icon = <Icon name={caution ? "flag" : "info"} size={variant === "compact" ? 14 : 16} />;
  const dismiss = thread && (
    <button
      type="button"
      className="button button-quiet icon-button shared-dismiss touch-target"
      aria-label={t("shared.dismiss")}
      title={t("shared.dismiss")}
      onClick={() => dismissShared(thread, folder)}
    >
      <Icon name="close" size={14} />
    </button>
  );
  if (variant === "compact")
    return (
      <span className={`shared-note shared-compact is-${folder.level}`} data-level={folder.level}>
        {icon}
        <span>{t(caution ? "shared.short_caution" : "shared.short_info")}</span>
        {dismiss}
      </span>
    );
  return (
    <div className={`shared-note shared-full is-${folder.level}`} data-level={folder.level} role="note">
      <p className="shared-title">
        {icon}
        <span>{t(caution ? "shared.caution" : "shared.info", { refs })}</span>
        {dismiss}
      </p>
      <ul className="shared-others">
        {folder.others.map((o) => (
          <li key={o.conversation}>
            {o.ref ? <Ltr value={o.ref} /> : o.agent ? <Ltr value={o.agent} /> : null}
            <span className="shared-write" data-write={o.write_state}>
              {t(WRITE_KEYS[o.write_state] ?? WRITE_KEYS.unknown)}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
