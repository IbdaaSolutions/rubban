import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, setCsrf, type Me } from "../api";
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
import { Agents } from "./Agents";
import { Home } from "./Home";
import { Setup } from "./Setup";
import { Wizard } from "./Wizard";
import { ProjectSettings } from "./ProjectSettings";
import { Readiness } from "./Readiness";
import { DangerZone } from "./DangerZone";
import { ServerSettings } from "./ServerSettings";
import {
  announceReset,
  RESET_UNDER_WAY,
  ResetScreen,
  useResetSeen,
} from "./ResetScreen";
import { Search } from "./Search";
import { Spaces } from "./Spaces";
import { go, href, navigate, useRoute, type Pane } from "./router";
import { TerminalHost } from "./TerminalHost";
import { NeedsYouOverlay } from "./NeedsYouOverlay";
import { ConsoleHost } from "./ConsoleHost";
import { dropConsole, setConsoleSwitch, useConsoleOpen } from "./consoleStore";
import { setContextHidden, useContextHidden } from "./contextHidden";
import { Thread } from "./Thread";
import { ThreadList } from "./ThreadList";
import { useLayout } from "./layout";
import { applyComic, applyHalo, applyPalette, applyTheme } from "./theme";
import { Usage } from "./Usage";
import { Users } from "./Users";
import { WhyNote } from "../components/WhyNote";
import { NotInTicket } from "./Roster";
import { PaneTabs, type PaneState } from "./LeftPane";
import { useTicketRoute } from "./ticketRoute";
import { rosterAgent, threadOf, ticketCard } from "./tickets";
import { railHidden } from "./viewPrefs";
import { readLastProject, writeLastProject } from "./lastTicket";

export function App() {
  const { t } = useTranslation();
  const route = useRoute();
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const [resetPhase, endReset] = useResetSeen(); // 012 US8: a reset seen on this device

  // Resolves once the board knows who is signed in (or that no one is): the setup page waits
  // for it before it moves on, so no other page shows in between.
  const loadMe = useCallback(() => {
    return api.me().then(
      async (m) => {
        setCsrf(m.csrf);
        applyTheme(m.theme);
        applyPalette(m.palette);
        applyComic(m.comic);
        applyHalo(m.halo); // 014: independent of Comic style (the board's style vs what floats)
        await setLanguage(pickLocale(m.locale));
        setMe(m);
      },
      (err: unknown) => {
        if (err instanceof ApiError && err.code === "resetting")
          announceReset(null);
        setMe(null);
      },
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

  // 012: the setup link's page comes before sign-in and before every other place (research R12).
  if (route.name === "setup") return <Setup onSignedIn={loadMe} />;
  // 012 US8: being reset, or reset: one steady page, as the service answers (ResetScreen.tsx).
  if (resetPhase !== undefined)
    return (
      <ResetScreen
        phase={resetPhase}
        onBack={() => {
          endReset();
          void loadMe();
        }}
      />
    );
  if (me === undefined) return <p className="center">{t("board.loading")}</p>;
  if (me === null) return <Login onSignedIn={loadMe} />;
  return (
    <LiveProvider>
      <ResetWatch />
      <Shell me={me} />
    </LiveProvider>
  );
}

/** The live summary says Rubban is being reset (012 US8): the board shows the reset page. Only a
 *  reset under way does; "interrupted" or "finished" (said after a start) is a note, not a state. */
function ResetWatch() {
  const { reset } = useLive();
  const phase = reset?.phase ?? null;
  useEffect(() => {
    if (phase !== null && RESET_UNDER_WAY.has(phase)) announceReset(phase);
  }, [phase]);
  return null;
}

// The shell (FR-088, 002 US3): Home across projects; inside a project, its list and a thread side
// by side on wider screens, one at a time on phones (Home → project → list → conversation); the
// terminal over them on request; user management in the main pane.
function Shell({ me }: { me: Me }) {
  const { t } = useTranslation();
  const route = useRoute();
  const layout = useLayout();
  const {
    cards,
    workspace,
    projects,
    project,
    view,
    ticket: liveTicket,
  } = useLive();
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
      navigate(href({ ...route, terminal: false }), true, window.history.state);
    } else if (terminalJust && consoleOpen) dropConsole(); // the terminal took its entry (router.ts)
  }, [consoleOpen, terminalOpen, route]);
  useEffect(() => closeTool(false), [route]);
  const wanted =
    route.name === "list" ||
    route.name === "thread" ||
    route.name === "history" ||
    route.name === "settings" ||
    route.name === "manage_agents" ||
    route.name === "ticket"
      ? route.project
      : null;
  // 011: a conversation (ticket) by its reference, resolved before anything of it is viewed.
  const opened = useTicketRoute(
    route.name === "ticket" ? route : null,
    me.id ?? me.username,
  );
  const ticketId =
    route.name === "ticket" && opened.status === "found" ? opened.ticket : null;
  const ticket =
    ticketId !== null && liveTicket?.id === ticketId ? liveTicket : null;

  // The console's project (009 FR-005): the one the address names, none on Home and the other
  // views outside a project. More (the phone's way to it) is not a place: it keeps the project of
  // the page it was opened from.
  const [placeProject, setPlaceProject] = useState<string | null>(wanted);
  if (route.name !== "more" && placeProject !== wanted) setPlaceProject(wanted); // kept during render
  const consoleProject = route.name === "more" ? placeProject : wanted;

  // The address names the project; the feed follows it.
  const resolving = route.name === "ticket" && ticketId === null;
  useEffect(() => {
    if (wanted && !resolving) view(wanted, ticketId);
  }, [wanted, ticketId, resolving, view]);
  // On the board's own pages (Projects, Usage, Users, More) the pane is the project opened last
  // on this device (while it exists), never just the one the service started first. Home and
  // search span every project, and a conversation found there views its own project.
  const user = me.id ?? me.username;
  const boardPage =
    route.name === "spaces" ||
    route.name === "usage" ||
    route.name === "users" ||
    route.name === "more" ||
    route.name === "readiness" ||
    route.name === "danger" ||
    route.name === "server";
  useEffect(() => {
    if (wanted) writeLastProject(user, wanted);
  }, [wanted, user]);
  useEffect(() => {
    if (!boardPage || projects === null) return;
    const last = readLastProject(user);
    if (last && projects.some((p) => p.project === last)) view(last);
  }, [boardPage, projects, user, view]);
  // An address from before projects: the same place, in the project being viewed.
  useEffect(() => {
    if (
      (route.name === "thread" || route.name === "history") &&
      route.project === null &&
      project
    )
      go({ ...route, project }, true);
  }, [route, project]);

  const thread = route.name === "thread" ? route.thread : null;
  // On wider screens the list never stands alone: with no thread chosen, the room is shown; in a
  // conversation, the thread of the agent it started on (a phone lists its agents first).
  const named = opened.status === "found" ? opened.agent : null; // a thread reference's agent
  const ticketThread =
    route.name === "ticket"
      ? (route.thread ??
        named ??
        (ticket ? threadOf(ticket.started_agent) : null))
      : null;
  const shown = thread ?? ticketThread ?? ROOM;
  // An agent chosen by name (?agent=) that has a thread here: written as its thread ID (FR-005a).
  const namedRow =
    route.name === "ticket" && route.thread !== null && ticket
      ? rosterAgent(ticket, route.thread)
      : null;
  useEffect(() => {
    if (route.name === "ticket" && route.thread !== null && namedRow?.thread_id)
      go(
        {
          name: "ticket",
          project: route.project,
          ref: namedRow.thread_id,
          thread: null,
          pane: route.pane ?? null,
        },
        true,
      );
  }, [route, namedRow?.thread_id]);
  // 011 FR-011b: the left pane's tab and depth, from the address alone.
  const routePane =
    route.name === "ticket" || route.name === "thread" || route.name === "list"
      ? (route.pane ?? null)
      : null;
  const pane: PaneState =
    routePane === "conversations" || routePane === "agents"
      ? { tab: routePane, open: false }
      : route.name === "ticket"
        ? { tab: "conversations", open: true }
        : route.name === "thread"
          ? { tab: "agents", open: true }
          : { tab: "conversations", open: false };
  const tabHref = (p: Pane) =>
    route.name === "ticket" || route.name === "thread" || route.name === "list"
      ? href({ ...route, pane: p })
      : wanted
        ? href({ name: "list", project: wanted, pane: p })
        : "/";
  // A phone shows the pane as its own screen when the address asks for it (a list, or what is
  // opened in it); otherwise the thread. A project's home on a phone is its deck, under the tabs.
  const phone = layout === "phone";
  const paneScreen =
    phone &&
    routePane !== null &&
    (route.name !== "list" || routePane === "conversations");
  const listRail =
    route.name === "list" &&
    routePane !== null &&
    !(phone && routePane === "agents");
  const unknownProject =
    wanted !== null &&
    projects !== null &&
    !projects.some((p) => p.project === wanted);
  // Home and search span every project: no one project's list beside them (nor adding one, 012;
  // anyone but the owner is shown Home there).
  const home =
    route.name === "home" ||
    route.name === "queue" ||
    route.name === "search" ||
    route.name === "spaces" ||
    route.name === "more" ||
    route.name === "new_project" ||
    route.name === "usage";
  // More is the phone's; wider screens have the icon navigation and the account menu instead.
  useEffect(() => {
    if (route.name === "more" && layout !== "phone") go({ name: "home" }, true);
  }, [route.name, layout]);
  // Only the owner adds a project (012): anyone else is taken to Home, the address replaced, so
  // Home is never shown under the new-project address. Readiness and the danger zone too (US6, US8).
  useEffect(() => {
    if (
      (route.name === "new_project" ||
        route.name === "readiness" ||
        route.name === "danger" ||
        route.name === "server") &&
      !me.is_owner
    )
      go({ name: "home" }, true);
  }, [route.name, me.is_owner]);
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
    if (route.name === "readiness" && me.is_owner) return <Readiness />;
    if (route.name === "danger" && me.is_owner) return <DangerZone />;
    if (route.name === "server" && me.is_owner) return <ServerSettings />;
    if (route.name === "settings" && me.is_owner && !unknownProject)
      return <ProjectSettings key={route.project} project={route.project} />;
    if (route.name === "manage_agents" && !unknownProject)
      return (
        <Agents
          key={route.project}
          project={route.project}
          owner={me.is_owner}
        />
      );
    if (unknownProject)
      return (
        <section className="thread thread-empty">
          <p>{t("home.unknown_project")}</p>
          <a className="button" href="/">
            {t("home.title")}
          </a>
        </section>
      );
    if (route.name === "conversation")
      return <Conversation key={route.id} id={route.id} />;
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
    if (route.name === "history")
      return (
        <ConversationList
          key={`${project}-${route.thread ?? ""}`}
          thread={route.thread}
        />
      );
    if (route.name === "list")
      return (
        <div className="project-home">
          {/* A phone's project screen: the pane's two tabs, the deck being its agents (FR-011b). */}
          {phone && <PaneTabs tab="agents" hrefOf={tabHref} />}
          <Deck layout={layout} owner={me.is_owner} />
        </div>
      );
    if (route.name === "ticket") {
      if (opened.status === "missing")
        return (
          <section className="thread thread-empty">
            <p>{t("roster.not_found", { ref: opened.ref })}</p>
            <a
              className="button"
              href={href({
                name: "history",
                project: route.project,
                thread: null,
              })}
            >
              {t("history.title_all")}
            </a>
          </section>
        );
      if (opened.status === "failed")
        return (
          <section className="thread thread-empty">
            <p role="alert">{t("roster.open_failed")}</p>
          </section>
        );
      if (!ticket) return <p className="center">{t("board.loading")}</p>;
      if (!rosterAgent(ticket, shown))
        return (
          <NotInTicket
            key={`${ticket.id}-${shown}`}
            ticket={ticket}
            thread={shown}
          />
        );
      return (
        <Thread
          key={`${project}-${ticket.id}-${shown}`}
          thread={shown}
          owner={me.is_owner}
          ticket={ticket}
        />
      );
    }
    return (
      <Thread key={`${project}-${shown}`} thread={shown} owner={me.is_owner} />
    );
  };
  // Beside a thread at wide widths: the live session pane (also showing an open file).
  const inTicket =
    route.name === "ticket" &&
    ticket !== null &&
    rosterAgent(ticket, shown) !== null;
  const paneShown =
    (route.name === "thread" || inTicket) &&
    layout === "wide" &&
    !unknownProject &&
    cards !== null;
  const paneThread = route.name === "thread" ? route.thread : shown;
  const paneCard =
    route.name === "ticket"
      ? ticketCard(cards, rosterAgent(ticket, shown))
      : cardFor(cards, paneThread);
  const tabs =
    layout === "wide" &&
    route.name === "thread" &&
    !unknownProject &&
    workspace?.workspace;
  // The conversations pane beside a page (split and wide) may be hidden on this device for the
  // page's room; never the list's own screen, where it is the page.
  const railOffered = layout !== "phone" && !home && route.name !== "list";
  const railOff = railHidden.use() && railOffered;
  const rail = !home && (route.name !== "list" || listRail) && !railOff;

  return (
    <div
      className="shell"
      data-layout={layout}
      data-view={home ? "home" : paneScreen ? "list" : "main"}
      data-rail={rail ? "shown" : "none"}
    >
      <a
        className="skip-link"
        href="#message-box"
        onClick={(e) => {
          e.preventDefault(); // in the page: focus moves to the box, the address stays
          document.querySelector<HTMLTextAreaElement>(".message-box")?.focus();
        }}
      >
        {t("nav.skip_to_message")}
      </a>
      <Header me={me} rail={railOffered ? !railOff : undefined} />
      <CommandPalette />
      {layout === "wide" && <IconNav route={route} owner={me.is_owner} />}
      <div className="workspace">
        {rail && (
          <ThreadList
            selected={
              route.name === "history"
                ? route.thread
                : route.name === "users" || route.name === "conversation"
                  ? null
                  : shown
            }
            ticket={route.name === "ticket" ? ticket : undefined}
            pane={pane}
            tabHref={tabHref}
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
          ) : route.name === "new_project" && me.is_owner ? (
            <Wizard key={user} user={user} />
          ) : home ? (
            <Home
              owner={me.is_owner}
              open={
                route.name === "queue"
                  ? { project: route.project, card: route.card }
                  : null
              }
            />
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
            key={`${project}-${ticketId ?? ""}-${paneThread}`}
            project={project}
            thread={paneThread}
            name={paneThread === ROOM ? t("room.lead") : paneThread}
            card={paneCard}
          />
        )}
        {tool && !paneShown && (
          <ToolDialog tool={tool} phone={layout === "phone"} />
        )}
        {file && !paneShown && (
          <FileDialog
            open={file}
            local={me.local === true}
            phone={layout === "phone"}
          />
        )}
        {route.name === "thread" && route.terminal && (
          <TerminalHost thread={route.thread} cardId={route.card ?? null} />
        )}
        {/* 012 US9: a needs-you item over the page (?item=); Back closes it. */}
        <NeedsYouOverlay />
        <ConsoleHost project={consoleProject} />
      </div>
      {/* The footer (connection, versions, the rub console) from the split width up: an unfolded
          foldable or a tablet keeps the way into the console. Phones have it under More. */}
      {layout !== "phone" && <AppFooter />}
      {layout === "phone" && <BottomTabs route={route} />}
      <WhyNote />
    </div>
  );
}
