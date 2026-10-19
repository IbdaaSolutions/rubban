import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, setCsrf, type Me } from "../api";
import { Ltr } from "../components/Ltr";
import { pickLocale, setLanguage } from "../i18n";
import { Header } from "./Header";
import { LiveProvider, ROOM, useLive } from "./live";
import { Login } from "./Login";
import { useRoute } from "./router";
import { TerminalHost } from "./TerminalHost";
import { Thread } from "./Thread";
import { ThreadList } from "./ThreadList";
import { applyTheme } from "./theme";
import { Users } from "./Users";

export function App() {
  const { t } = useTranslation();
  const [me, setMe] = useState<Me | null | undefined>(undefined);

  const loadMe = useCallback(() => {
    api.me().then(
      async (m) => {
        setCsrf(m.csrf);
        applyTheme(m.theme);
        await setLanguage(pickLocale(m.locale));
        setMe(m);
      },
      () => setMe(null),
    );
  }, []);

  useEffect(() => {
    loadMe();
    const signedOut = () => {
      setCsrf(null);
      setMe(null);
    };
    window.addEventListener("rubban:signed-out", signedOut);
    return () => window.removeEventListener("rubban:signed-out", signedOut);
  }, [loadMe]);

  if (me === undefined) return <p className="center">{t("board.loading")}</p>;
  if (me === null) return <Login onSignedIn={loadMe} />;
  return (
    <LiveProvider>
      <Shell me={me} />
    </LiveProvider>
  );
}

// The workspace shell (FR-088): list and thread side by side on wider screens, one at a time on
// phones; the terminal over them on request; user management in the main pane.
function Shell({ me }: { me: Me }) {
  const { t } = useTranslation();
  const route = useRoute();
  const { cards, workspace } = useLive();
  const thread = route.name === "thread" ? route.thread : null;
  // On wider screens the list never stands alone: with no thread chosen, the room is shown.
  const shown = thread ?? ROOM;

  return (
    <div className="shell" data-view={route.name === "list" ? "list" : "main"}>
      <a
        className="skip-link"
        href="#message-box"
        onClick={(e) => {
          e.preventDefault(); // the hash is our router: move focus instead of navigating
          document.querySelector<HTMLTextAreaElement>(".message-box")?.focus();
        }}
      >
        {t("nav.skip_to_message")}
      </a>
      <Header me={me} />
      <div className="workspace">
        <ThreadList selected={route.name === "users" ? null : shown} />
        <main className="main">
          {cards === null ? (
            <p className="center">{t("board.loading")}</p>
          ) : route.name === "users" && me.is_owner ? (
            <Users />
          ) : workspace?.workspace === null ? (
            <section className="thread thread-empty">
              <h1>{t("board.no_workspace_title")}</h1>
              <p>{t("board.no_workspace_body")}</p>
              <p>
                <code>
                  <Ltr value="rub up" />
                </code>
              </p>
            </section>
          ) : (
            <Thread key={shown} thread={shown} />
          )}
        </main>
        {route.name === "thread" && route.terminal && <TerminalHost thread={route.thread} />}
      </div>
    </div>
  );
}
