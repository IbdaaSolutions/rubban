import { useTranslation } from "react-i18next";

import { Icon } from "../components/Icon";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { Markdown } from "../components/Markdown";
import { Modal } from "../components/Modal";
import { notesLink } from "./updates";

// 018 US2: the offered release's own notes in an overlay, with the way to its release page. The
// notes are the release's text, as written (not board strings, so never translated); they go
// through the board's one Markdown renderer, which runs no HTML, loads no image and keeps only
// http, https and mailto links. The link out is the existing check: the project's own release
// pages only.

export interface ReleaseNotesOffer {
  version: string;
  notes_url: string;
  notes?: string | null;
  notes_cut?: boolean;
}

export function ReleaseNotes({ offer, onClose }: { offer: ReleaseNotesOffer; onClose: () => void }) {
  const { t } = useTranslation();
  const page = notesLink(offer.notes_url);
  const notes = typeof offer.notes === "string" && offer.notes.trim() ? offer.notes : null;
  return (
    <Modal
      variant="sheet"
      className="release-notes"
      title={withIslands(t("updates.notes_title", { version: slot("version") }), { version: <Ltr value={offer.version} /> })}
      onClose={onClose}
      initialFocus=".bottom-sheet-close" // at the top: never the link below up to 32 KB of notes
    >
      <div className="release-notes-body" dir="auto">
        {notes ? <Markdown text={notes} /> : <p className="thread-record-note">{t("updates.notes_none")}</p>}
      </div>
      {notes && offer.notes_cut && <p className="thread-record-note">{t("updates.notes_cut")}</p>}
      {page && (
        <p className="action-buttons">
          <a className="button" href={page} target="_blank" rel="noopener noreferrer">
            <Icon name="open_app" size={16} />
            {t("updates.notes_open_github")}
          </a>
        </p>
      )}
    </Modal>
  );
}
