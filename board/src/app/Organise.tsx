import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type ConversationItem } from "../api";
import { CopyIsYours, shownState } from "../components/ConversationState";
import { Menu } from "../components/Menu";
import { Confirm, refusalText } from "./ConversationActions";

// Organise a conversation (002 US4, FR-033 to FR-035): rename and archive are shared, pins are
// the viewer's own. Archiving a running conversation stops it first, after asking (FR-034).
// Clearing a record asks first and says that Claude Code's own history is not touched (FR-035).
// Every board sees the change through the live feed; this one also takes the answer at once.

const MAX_TITLE = 200; // the service's limit

type Step = "menu" | "rename" | "archive_running" | "clear";

export function ConversationMenu({
  conversation,
  onChanged,
  quiet = false,
}: {
  conversation: ConversationItem;
  onChanged: (c: ConversationItem) => void;
  quiet?: boolean;
}) {
  const { t } = useTranslation();
  const [step, setStep] = useState<Step>("menu");
  const [title, setTitle] = useState(conversation.title);
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inputId = useId();
  const state = shownState(conversation);
  const live = state === "running" || state === "starting";
  const label = t("organise.menu", { title: conversation.title || t("history.untitled") });

  const act = async (fn: () => Promise<{ conversation: ConversationItem }>, close: () => void) => {
    setBusy(true);
    setFailed(null);
    try {
      onChanged((await fn()).conversation);
      setStep("menu");
      close();
    } catch (err) {
      setFailed(refusalText(t, err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Menu
      label={label}
      button={<span aria-hidden="true">⋯</span>}
    >
      {(close) => (
        <div className={quiet ? "organise organise-row" : "organise"}>
          {step === "rename" ? (
            <form
              className="organise-form"
              onSubmit={(e) => {
                e.preventDefault();
                void act(() => api.renameConversation(conversation.id, title.trim()), close);
              }}
            >
              <label className="field" htmlFor={inputId}>
                <span>{t("organise.title_label")}</span>
                <input
                  id={inputId}
                  className="input"
                  dir="auto"
                  value={title}
                  maxLength={MAX_TITLE}
                  onChange={(e) => setTitle(e.target.value)}
                  autoFocus
                />
              </label>
              <div className="action-buttons">
                <button type="submit" className="button button-primary" disabled={busy || title.trim() === ""}>
                  {t("organise.save")}
                </button>
                <button type="button" className="button" onClick={() => setStep("menu")}>
                  {t("action.cancel")}
                </button>
              </div>
            </form>
          ) : step === "archive_running" ? (
            <Confirm
              text={t("organise.confirm_archive_running")}
              confirmLabel={t("organise.stop_and_archive")}
              onCancel={() => setStep("menu")}
              onConfirm={() =>
                void act(async () => {
                  await api.conversationAction(conversation.id, "stop").catch((err: unknown) => {
                    // Already stopped is what was wanted; anything else stops here.
                    if (!(err instanceof ApiError && err.code === "not_running")) throw err;
                  });
                  return api.archiveConversation(conversation.id, true);
                }, close)
              }
            >
              <CopyIsYours conversation={conversation} />
            </Confirm>
          ) : step === "clear" ? (
            <Confirm
              text={t("organise.confirm_clear")}
              confirmLabel={t("organise.clear")}
              onCancel={() => setStep("menu")}
              onConfirm={() => void act(() => api.clearRecord(conversation.id), close)}
            />
          ) : (
            <>
              <button type="button" className="menu-item" onClick={() => setStep("rename")}>
                {t("organise.rename")}
              </button>
              <button
                type="button"
                className="menu-item"
                disabled={busy}
                onClick={() => void act(() => api.pinConversation(conversation.id, !conversation.pinned), close)}
              >
                {t(conversation.pinned ? "organise.unpin" : "organise.pin")}
              </button>
              <button
                type="button"
                className="menu-item"
                disabled={busy}
                onClick={() =>
                  conversation.state === "archived"
                    ? void act(() => api.archiveConversation(conversation.id, false), close)
                    : live
                      ? setStep("archive_running")
                      : void act(() => api.archiveConversation(conversation.id, true), close)
                }
              >
                {t(conversation.state === "archived" ? "organise.unarchive" : "organise.archive")}
              </button>
              <hr className="menu-rule" />
              <button type="button" className="menu-item menu-danger" onClick={() => setStep("clear")}>
                {t("organise.clear")}
              </button>
            </>
          )}
          {busy && (
            <p className="menu-note" role="status">
              {t("conversation.busy")}
            </p>
          )}
          {failed && (
            <p className="menu-note" role="alert">
              {failed}
            </p>
          )}
        </div>
      )}
    </Menu>
  );
}
