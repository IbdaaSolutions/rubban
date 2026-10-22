import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, setCsrf, type Me } from "../api";
import { Ltr } from "../components/Ltr";
import { pickLocale, setLanguage } from "../i18n";
import { Conversation } from "./Conversation";
import { Deck } from "./Deck";
import { AppFooter } from "./AppFooter";
import { BottomTabs } from "./BottomTabs";
import { IconNav } from "./IconNav";
import { More } from "./More";
import { TabStrip } from "./TabStrip";
import { jumpTarget } from "../components/keys";
import { ConversationList } from "./ConversationList";
import { Header } from "./Header";
import { cardFor, LiveProvider, ROOM, useLive } from "./live";
import { ContextPane } from "./ContextPane";
import { FileDialog } from "./FileViewer";
import { closeFile, useOpenFile } from "./fileView";
import { ToolDialog } from "./WorkbenchPanes";
import { closeTool, useOpenTool } from "./workbench";
import { Login } from "./Login";
import { CommandPalette } from "./CommandPalette";
import { Home } from "./Home";
import { ProjectSettings } from "./ProjectSettings";
import { Search } from "./Search";
import { Spaces } from "./Spaces";
import { go, href, useRoute } from "./router";
import { TerminalHost } from "./TerminalHost";
import { ConsoleHost } from "./ConsoleHost";
import { dropConsole, setConsoleSwitch, useConsoleOpen } from "./consoleStore";
import { setContextHidden, useContextHidden } from "./contextHidden";
import { Thread } from "./Thread";
import { ThreadList } from "./ThreadList";
import { useLayout } from "./layout";
import { applyPalette, applyTheme } from "./theme";
import { Usage } from "./Usage";
import { Users } from "./Users";
import { WhyNote } from "../components/WhyNote";

export function App() {
  const { t } = useTranslation();
  const [me, setMe] = useState<Me | null | undefined>(undefined);

  const loadMe = useCallback(() => {
    api.me().then(
      async (m) => {
        setCsrf(m.csrf);
        applyTheme(m.theme);
        applyPalette(m.palette);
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
  const layout = useLayout();
  const { cards, workspace, projects, project, view } = useLive();
  const contextHidden = useContextHidden();
  const file = useOpenFile(); // 004 US4: a file a reply named, open now
  // Another place closes it: the file belongs to the reply it was opened from.
  useEffect(() => closeFile(false), [route]);
  const tool = useOpenTool(); // 007: a workbench tool opened from a thread's toolbar
  // 009: the rub console is offered to the owner only, as the service says (on, off, unavailable).
  useEffect(() => {
    setConsoleSwitch(me.is_owner ? (me.console ?? "off") : null);
    return () => {
      dropConsole();
      setConsoleSwitch(null); // signed out: no entry, no sheet
    };
  }, [me.is_owner, me.console]);
  // One terminal drawer at a time (the wide grid has room for one): the one opened last stays.
  const consoleOpen = useConsoleOpen();
  const terminalOpen = route.name === "thread" && route.terminal;
  const was = useRef({ console: consoleOpen, terminal: terminalOpen });
  useEffect(() => {
    const consoleJust = consoleOpen && !was.current.console;
    const terminalJust = terminalOpen && !was.current.terminal;
    was.current = { console: consoleOpen, terminal: terminalOpen };
    if (consoleJust && route.name === "thread" && route.terminal) {
      // The console's own history entry keeps its state; only the address loses /terminal.
      window.history.replaceState(window.history.state, "", href({ ...route, terminal: false }));
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    } else if (terminalJust && consoleOpen) dropConsole(); // the terminal took its entry (router.ts)
  }, [consoleOpen, terminalOpen, route]);
  useEffect(() => closeTool(false), [route]);
  const wanted =
    route.name === "list" || route.name === "thread" || route.name === "history" || route.name === "settings"
      ? route.project
      : null;

  // The console's project (009 FR-005): the one the address names, none on Home and the other
  // views outside a project. More (the phone's way to it) is not a place: it keeps the project of
  // the page it was opened from.
  const [placeProject, setPlaceProject] = useState<string | null>(wanted);
  if (route.name !== "more" && placeProject !== wanted) setPlaceProject(wanted); // kept during render
  const consoleProject = route.name === "more" ? placeProject : wanted;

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
  const home =
    route.name === "home" ||
    route.name === "queue" ||
    route.name === "search" ||
    route.name === "spaces" ||
    route.name === "more" ||
    route.name === "usage";
  // More is the phone's; wider screens have the icon navigation and the account menu instead.
  useEffect(() => {
    if (route.name === "more" && layout !== "phone") go({ name: "home" }, true);
  }, [route.name, layout]);
  // Alt/Option+0–9 open the Lead and the agents in deck order (FR-016): only opens, never answers.
  const agents = (workspace?.members ?? []).map((m) => m.name);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const to = project ? jumpTarget(e, agents) : null;
      if (!to || !project) return;
      e.preventDefault();
      go({ name: "thread", project, thread: to, terminal: false });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [project, agents.join("\u0000")]); // eslint-disable-line react-hooks/exhaustive-deps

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
    if (route.name === "list") return <Deck layout={layout} owner={me.is_owner} />;
    return <Thread key={`${project}-${shown}`} thread={shown} owner={me.is_owner} />;
  };
  // Beside a thread at wide widths: the live session pane (also showing an open file).
  const paneShown = route.name === "thread" && layout === "wide" && !unknownProject && cards !== null;
  const tabs = layout === "wide" && route.name === "thread" && !unknownProject && workspace?.workspace;

  return (
    <div
      className="shell"
      data-layout={layout}
      data-view={home ? "home" : "main"}
      data-rail={home || route.name === "list" ? "none" : "shown"}
    >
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
      {layout === "wide" && <IconNav route={route} owner={me.is_owner} />}
      <div className="workspace">
        {!home && route.name !== "list" && (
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
        <main className={tabs ? "main main-tabs" : "main"}>
          {tabs && <TabStrip current={route.thread} />}
          {route.name === "more" ? (
            <More owner={me.is_owner} />
          ) : route.name === "usage" ? (
            <Usage query={route.query} />
          ) : route.name === "search" ? (
            <Search key={route.query} query={route.query} />
          ) : route.name === "spaces" && me.is_owner ? (
            <Spaces />
          ) : home ? (
            <Home owner={me.is_owner} open={route.name === "queue" ? { project: route.project, card: route.card } : null} />
          ) : (
            main()
          )}
        </main>
        {paneShown && (!contextHidden || file || tool) && (
          <ContextPane
            file={file}
            tool={tool}
            local={me.local === true}
            onHide={() => setContextHidden(true)}
            key={`${project}-${route.thread}`}
            project={project}
            thread={route.thread}
            name={route.thread === ROOM ? t("room.lead") : route.thread}
            card={cardFor(cards, route.thread)}
          />
        )}
        {tool && !paneShown && <ToolDialog tool={tool} phone={layout === "phone"} />}
        {file && !paneShown && <FileDialog open={file} local={me.local === true} phone={layout === "phone"} />}
        {route.name === "thread" && route.terminal && <TerminalHost thread={route.thread} cardId={route.card ?? null} />}
        <ConsoleHost project={consoleProject} />
      </div>
      {layout === "wide" && <AppFooter />}
      {layout === "phone" && <BottomTabs route={route} />}
      <WhyNote />
    </div>
  );
}
