import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, setCsrf, type Me } from "../api";
import { Ltr } from "../components/Ltr";
import { pickLocale, setLanguage } from "../i18n";
import { Conversation } from "./Conversation";
import { ConversationList } from "./ConversationList";
import { Header } from "./Header";
import { LiveProvider, ROOM, useLive } from "./live";
import { Login } from "./Login";
import { CommandPalette } from "./CommandPalette";
import { Home } from "./Home";
import { ProjectSettings } from "./ProjectSettings";
import { Search } from "./Search";
import { Spaces } from "./Spaces";
import { go, useRoute } from "./router";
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

// The shell (FR-088, 002 US3): Home across projects; inside a project, its list and a thread side
// by side on wider screens, one at a time on phones (Home → project → list → conversation); the
// terminal over them on request; user management in the main pane.
function Shell({ me }: { me: Me }) {
  const { t } = useTranslation();
  const route = useRoute();
  const { cards, workspace, projects, project, view } = useLive();
  const wanted =
    route.name === "list" || route.name === "thread" || route.name === "history" || route.name === "settings"
      ? route.project
      : null;

  // The address names the project; the feed follows it.
  useEffect(() => {
    if (wanted) view(wanted);
  }, [wanted, view]);
  // An address from before projects: the same place, in the project being viewed.
  useEffect(() => {
    if ((route.name === "thread" || route.name === "history") && route.project === null && project)
      go({ ...route, project }, true);
  }, [route, project]);

  const thread = route.name === "thread" ? route.thread : null;
  // On wider screens the list never stands alone: with no thread chosen, the room is shown.
  const shown = thread ?? ROOM;
  const unknownProject = wanted !== null && projects !== null && !projects.some((p) => p.project === wanted);
  // Home and search span every project: no one project's list beside them.
  const home = route.name === "home" || route.name === "search" || route.name === "spaces";

  const main = () => {
    if (route.name === "users" && me.is_owner) return <Users />;
    if (route.name === "settings" && me.is_owner && !unknownProject)
      return <ProjectSettings key={route.project} project={route.project} />;
    if (unknownProject)
      return (
        <section className="thread thread-empty">
          <p>{t("home.unknown_project")}</p>
          <a className="button" href="#/">
            {t("home.title")}
          </a>
        </section>
      );
    if (route.name === "conversation") return <Conversation key={route.id} id={route.id} />;
    if (cards === null) return <p className="center">{t("board.loading")}</p>;
    if (workspace?.workspace === null)
      return (
        <section className="thread thread-empty">
          <h1>{t("board.no_workspace_title")}</h1>
          <p>{t("board.no_workspace_body")}</p>
          <p>
            <code>
              <Ltr value="rub up" />
            </code>
          </p>
        </section>
      );
    if (route.name === "history") return <ConversationList key={`${project}-${route.thread ?? ""}`} thread={route.thread} />;
    return <Thread key={`${project}-${shown}`} thread={shown} />;
  };

  return (
    <div className="shell" data-view={home ? "home" : route.name === "list" && !unknownProject ? "list" : "main"}>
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
      <CommandPalette />
      <div className="workspace">
        {!home && (
          <ThreadList
            selected={
              route.name === "history"
                ? route.thread
                : route.name === "users" || route.name === "conversation"
                  ? null
                  : shown
            }
            allHistory={route.name === "history" && route.thread === null}
            owner={me.is_owner}
          />
        )}
        <main className="main">
          {route.name === "search" ? (
            <Search key={route.query} query={route.query} />
          ) : route.name === "spaces" && me.is_owner ? (
            <Spaces />
          ) : home ? (
            <Home owner={me.is_owner} />
          ) : (
            main()
          )}
        </main>
        {route.name === "thread" && route.terminal && <TerminalHost thread={route.thread} />}
      </div>
    </div>
  );
}
