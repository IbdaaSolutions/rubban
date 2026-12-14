import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, setCsrf, type Me } from "../api";
import { Ltr } from "../components/Ltr";
import { pickLocale, setLanguage } from "../i18n";
import { Conversation } from "./Conversation";
import { Deck } from "./Deck";
import { AccountProvider } from "./Account";
import { Banners } from "./Banners";
import { Modal } from "../components/Modal";
import { Sidebar, SidebarButton } from "./Sidebar";
import { SidebarEdge } from "./SidebarEdge";
import { MAIN_MIN, SIDEBAR_MIN, sidebarWidth, useWindowRem } from "./deviceLook";
import { TabStrip } from "./TabStrip";
import { jumpTarget } from "../components/keys";
import { ConversationList } from "./ConversationList";
import { LiveProvider, ROOM, useLive } from "./live";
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
import { Appearance } from "./Appearance";
import { UpdateNotice } from "./UpdateNotice";
import {
  announceReset,
  RESET_UNDER_WAY,
  ResetScreen,
  useResetSeen,
} from "./ResetScreen";
import { Search } from "./Search";
import { Spaces } from "./Spaces";
import { closeTicketTerminal, go, historyHref, href, navigate, useItem, useRoute } from "./router";
import { TerminalHost } from "./TerminalHost";
import { NeedsYouOverlay } from "./NeedsYouOverlay";
import { ConsoleHost } from "./ConsoleHost";
import { dropConsole, setConsoleSwitch, useConsoleOpen } from "./consoleStore";
import { Thread } from "./Thread";
import { useFoldedHead, useLayout } from "./layout";
import { applyComic, applyHalo, applyPalette, applyTheme } from "./theme";
import { Usage } from "./Usage";
import { Users } from "./Users";
import { WhyNote } from "../components/WhyNote";
import { NotInTicket } from "./Roster";
import { ConversationsList, useOpenTickets } from "./LeftPane";
import { useTicketRoute } from "./ticketRoute";
import { rosterAgent, threadOf } from "./tickets";
import { setDrawerOpen, sidebarCollapsed, useDrawerOpen } from "./viewPrefs";
import { useTerminalPlace } from "./terminalPlace";
import { focusTerminal } from "./terminal/terminalStore";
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

// The shell (016 FR-025 to FR-032): one sidebar (a drawer on a phone, collapsible elsewhere) and a
// main area: Overview across projects, a project's deck, a session with its one thin head, and the
// board's own pages. What must reach you with nothing pressed sits over the main area (Banners).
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
  // One terminal at a time over the main area: the one opened last stays.
  const consoleOpen = useConsoleOpen();
  const terminalOpen = (route.name === "thread" || route.name === "ticket") && route.terminal === true;
  const was = useRef({ console: consoleOpen, terminal: terminalOpen });
  useEffect(() => {
    const consoleJust = consoleOpen && !was.current.console;
    const terminalJust = terminalOpen && !was.current.terminal;
    was.current = { console: consoleOpen, terminal: terminalOpen };
    if (consoleJust && (route.name === "thread" || route.name === "ticket") && route.terminal) {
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
  // views outside a project.
  const consoleProject = wanted;

  // The address names the project; the feed follows it.
  const resolving = route.name === "ticket" && ticketId === null;
  useEffect(() => {
    if (wanted && !resolving) view(wanted, ticketId);
  }, [wanted, ticketId, resolving, view]);
  // On the board's own pages (Overview, Projects, Usage, Users) the sidebar's agents are the project
  // opened last on this device (while it exists), never just the one the service started first. A
  // conversation found in search views its own project.
  const user = me.id ?? me.username;
  const boardPage =
    route.name === "spaces" ||
    route.name === "usage" ||
    route.name === "users" ||
    route.name === "home" ||
    route.name === "readiness" ||
    route.name === "danger" ||
    route.name === "server" ||
    route.name === "appearance";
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
          terminal: route.terminal,
        },
        true,
      );
  }, [route, namedRow?.thread_id]);
  // 011 FR-011b: an old ?pane= address lands where it meant: the open conversations are a page of
  // the main area; its agents and its depth are the sidebar's now.
  const routePane =
    route.name === "ticket" || route.name === "thread" || route.name === "list"
      ? (route.pane ?? null)
      : null;
  const phone = layout === "phone";
  const unknownProject =
    wanted !== null &&
    projects !== null &&
    !projects.some((p) => p.project === wanted);
  // Home and search span every project (nor adding one, 012; anyone but the owner is shown Home there).
  const home =
    route.name === "home" ||
    route.name === "queue" ||
    route.name === "search" ||
    route.name === "spaces" ||
    route.name === "new_project" ||
    route.name === "usage";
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
      // The row that says it has this key, which may list the agent under its conversation.
      const row = document.querySelector<HTMLElement>(`a.side-link[aria-keyshortcuts="Alt+${e.code.slice(-1)}"]`);
      if (row) row.click();
      else go({ name: "thread", project, thread: to, terminal: false });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [project, agents.join("\u0000")]); // eslint-disable-line react-hooks/exhaustive-deps

  const openConversations = useOpenTickets(routePane === "conversations" ? project : null);
  const main = () => {
    if (route.name === "users" && me.is_owner) return <Users />;
    if (route.name === "readiness" && me.is_owner) return <Readiness />;
    if (route.name === "danger" && me.is_owner) return <DangerZone />;
    if (route.name === "server" && me.is_owner) return <ServerSettings />;
    if (route.name === "appearance") return <Appearance user={user} />;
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
            {t("sidebar.overview")}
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
    // The sidebar's history control: the open conversations, and from there all of them.
    if (routePane === "conversations" && project)
      return (
        <section className="thread conversations-page" aria-labelledby="pane-conversations">
          <ConversationsList project={project} items={openConversations.items} failed={openConversations.failed} current={ticket?.id ?? null} phone={phone} />
          <p className="threads-more">
            <a className="button touch-target" href={historyHref(project, null)}>
              {t("history.title_all")}
            </a>
          </p>
        </section>
      );
    if (route.name === "list")
      return (
        <div className="project-home">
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
          user={user}
          owner={me.is_owner}
          ticket={ticket}
          terminal={route.terminal === true}
        />
      );
    }
    return (
      <Thread
        key={`${project}-${shown}`}
        thread={shown}
        user={user}
        owner={me.is_owner}
        terminal={route.name === "thread" && route.terminal}
        terminalCard={route.name === "thread" ? (route.card ?? null) : null}
      />
    );
  };
  const inTicket =
    route.name === "ticket" &&
    ticket !== null &&
    rosterAgent(ticket, shown) !== null;
  // A session's own head holds the way to the sidebar; every other page has one thin bar for it.
  const members = (workspace?.members ?? []).map((m) => m.name);
  const sessionShown =
    routePane !== "conversations" &&
    !unknownProject &&
    cards !== null &&
    (inTicket || (route.name === "thread" && !!workspace?.workspace && (route.thread === ROOM || members.includes(route.thread))));
  const tabs =
    layout === "wide" &&
    route.name === "thread" &&
    !unknownProject &&
    workspace?.workspace;
  // The sidebar: a column, unless this device collapsed it; a drawer on a phone or a very short screen.
  const drawer = useFoldedHead();
  const drawerOpen = useDrawerOpen();
  const collapsed = sidebarCollapsed.use();
  const address = href(route); // going somewhere closes the drawer; a new object for the same place does not
  const item = useItem(); // and so does an item opening over the page
  useEffect(() => setDrawerOpen(false), [address, item]);
  // A terminal over the conversation (Overlay, Floating): Docked and a phone's are in Thread.
  const place = useTerminalPlace();
  const floatingTerminal = terminalOpen && !phone && place !== "docked";
  // 019 US3: the sidebar's width, this device's, dragged live from its edge; never more than leaves
  // the main area its minimum (the stored width is kept for a wider window).
  const storedSidebar = sidebarWidth(user).use();
  const [liveSidebar, setLiveSidebar] = useState<number | null>(null);
  const windowRem = useWindowRem();
  const sidebarW = Math.max(SIDEBAR_MIN, Math.min(liveSidebar ?? storedSidebar, windowRem - MAIN_MIN));
  const sidebarStyle = !drawer && !collapsed ? ({ "--sidebar-w": `${sidebarW}rem` } as CSSProperties) : undefined;
  const sidebar = (inDrawer: boolean) => (
    <Sidebar
      route={route}
      ticket={route.name === "ticket" ? ticket : null}
      selected={route.name === "thread" || inTicket ? shown : route.name === "history" ? route.thread : null}
      drawer={inDrawer}
    />
  );

  return (
    <div
      className="shell"
      data-layout={layout}
      data-view={home ? "home" : "main"}
      data-sidebar={drawer ? "drawer" : collapsed ? "collapsed" : "column"}
      style={sidebarStyle}
    >
      <a
        className="skip-link"
        href="#message-box"
        onClick={(e) => {
          e.preventDefault(); // in the page: focus moves to the box, the address stays
          const box = document.querySelector<HTMLElement>(".thread-conversation:not([hidden]) .message-box, .deck-lead .message-box");
          if (box) box.focus();
          else {
            // The terminal is what is open: its input, else the page's main area.
            const term = document.querySelector<HTMLElement>(".thread-terminal:not([hidden]) [data-terminal]");
            if (term?.dataset.terminal) focusTerminal(term.dataset.terminal);
            else document.querySelector<HTMLElement>("main")?.focus();
          }
        }}
      >
        {t("nav.skip_to_message")}
      </a>
      <AccountProvider me={me}>
        <CommandPalette owner={me.is_owner} />
        {!drawer && !collapsed && sidebar(false)}
        {!drawer && !collapsed && <SidebarEdge user={user} width={sidebarW} onLive={setLiveSidebar} />}
        {drawer && drawerOpen && (
          <Modal className="sidebar-drawer" label={t("sidebar.label")} onClose={() => setDrawerOpen(false)} backdropClose>
            {sidebar(true)}
          </Modal>
        )}
        <div className="workspace">
          <Banners />
          <UpdateNotice owner={me.is_owner} />
          {!sessionShown && (drawer || collapsed) && (
            <div className="page-bar">
              <SidebarButton drawer={drawer} />
              <span className="wordmark">{wanted ? <Ltr value={wanted} /> : t("app.name")}</span>
            </div>
          )}
          <main className={tabs ? "main main-tabs" : "main"} tabIndex={-1}>
            {tabs && <TabStrip current={route.thread} />}
            {route.name === "usage" ? (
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
          {/* 016: files and tools open over the board, at every width (never a column). */}
          {tool && <ToolDialog tool={tool} phone={phone} />}
          {file && (
            <FileDialog
              open={file}
              local={me.local === true}
              phone={phone}
            />
          )}
          {floatingTerminal && route.name === "thread" && (
            <TerminalHost thread={route.thread} cardId={route.card ?? null} />
          )}
          {floatingTerminal && route.name === "ticket" && inTicket && (
            <TerminalHost
              thread={shown}
              cardId={rosterAgent(ticket, shown)?.card ?? null}
              onClose={() => closeTicketTerminal(route)}
            />
          )}
          {/* 012 US9: a needs-you item over the page (?item=); Back closes it. */}
          <NeedsYouOverlay />
          <ConsoleHost project={consoleProject} />
        </div>
      </AccountProvider>
      <WhyNote />
    </div>
  );
}
