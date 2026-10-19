import { useTranslation } from "react-i18next";

import type { CardData } from "../api";
import { Ltr } from "../components/Ltr";

// The real session through ttyd, proxied behind the board's sign-in. The frame is always LTR:
// terminal content is never translated or mirrored (Constitution XI).
export function Terminal({ card, onBack }: { card: CardData; onBack: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="terminal-page">
      <div className="terminal-bar">
        <button type="button" className="button" onClick={onBack}>
          {t("terminal.back")}
        </button>
        <strong>
          <Ltr value={card.name} />
        </strong>
        <a className="button push-end" href={card.remote_control.url} target="_blank" rel="noreferrer noopener">
          {t(card.remote_control.kind === "session" ? "card.open_remote" : "card.open_remote_generic")}
        </a>
      </div>
      {card.terminal_available ? (
        <iframe className="terminal-frame" src={`/term/${encodeURIComponent(card.id)}/`} title={t("terminal.frame_title", { name: card.name })} />
      ) : (
        <p className="center">{t(`terminal.${card.terminal_state}`, { defaultValue: t("terminal.off") })}</p>
      )}
    </div>
  );
}
