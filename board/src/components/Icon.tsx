// Inline 24px stroke icons drawn for the board (docs/design/README.md, Iconography): 2px strokes,
// round caps. Always decorative: the button or link around one carries its name. Directional
// ones mirror in right-to-left text (`.mirror`).
const PATHS = {
  terminal: "M4 5 H20 V19 H4 Z M7.5 9.5 L10.5 12 L7.5 14.5 M12.5 15 H16.5",
  open_app: "M14 4 H20 V10 M20 4 L11 13 M18 14 V20 H4 V6 H10",
  history: "M4 12 A8 8 0 1 0 6.4 6.3 M4 4 V8 H8 M12 8 V12 L15 14",
  new: "M12 5 V19 M5 12 H19",
  interrupt: "M7 7 H17 V17 H7 Z",
  more: "M5 12 H5.01 M12 12 H12.01 M19 12 H19.01",
  globe: "M12 3 A9 9 0 1 1 11.99 3 Z M3 12 H21 M12 3 C8.5 6.5 8.5 17.5 12 21 M12 3 C15.5 6.5 15.5 17.5 12 21",
  palette:
    "M12 3 C7 3 3 7 3 12 C3 17 7 21 12 21 C13.4 21 14 20.2 14 19.2 C14 18.2 13 17.6 13 16.5 C13 15.6 13.8 15 15 15 H17 C19.4 15 21 13.4 21 11 C21 6.6 17 3 12 3 Z M7.5 11.5 H7.51 M9.5 7.5 H9.51 M14.5 7.5 H14.51 M17 11 H17.01",
  search: "M10.5 4 A6.5 6.5 0 1 1 10.49 4 Z M15.5 15.5 L20 20",
  home: "M4 11 L12 4 L20 11 M6.5 9 V20 H17.5 V9",
  projects: "M4 4 H10 V10 H4 Z M14 4 H20 V10 H14 Z M4 14 H10 V20 H4 Z M14 14 H20 V20 H14 Z",
  settings:
    "M12 9 A3 3 0 1 1 11.99 9 Z M12 2.5 V5 M12 19 V21.5 M2.5 12 H5 M19 12 H21.5 M5.3 5.3 L7.1 7.1 M16.9 16.9 L18.7 18.7 M5.3 18.7 L7.1 16.9 M16.9 7.1 L18.7 5.3",
  users: "M9 11 A3.5 3.5 0 1 1 8.99 11 Z M3 20 C3 16.5 5.7 14.5 9 14.5 C12.3 14.5 15 16.5 15 20 M16 4.5 A3.5 3.5 0 0 1 16 11.5 M17.5 14.7 C19.6 15.3 21 17.2 21 20",
  record: "M6 3 H15 L19 7 V21 H6 Z M14.5 3 V7.5 H19 M9 12 H16 M9 16 H14",
  back: "M15 5 L8 12 L15 19",
  forward: "M9 5 L16 12 L9 19",
  send: "M4 12 L20 4 L14 20 L11 13 Z M11 13 L20 4",
  close: "M6 6 L18 18 M18 6 L6 18",
  flag: "M6 21 V3 M6 4 H18 L14.5 8 L18 12 H6",
  team: "M8 10 A3 3 0 1 1 7.99 10 Z M16 10 A3 3 0 1 1 15.99 10 Z M2.5 20 C2.5 17 5 15.5 8 15.5 C11 15.5 13.5 17 13.5 20 M14 15.6 C17.4 15.2 21.5 16.4 21.5 20",
  lead: "M4 5 H20 V16 H11 L6 20 V16 H4 Z",
  panel: "M4 4 H20 V20 H4 Z M14 4 V20",
  rail: "M4 4 H20 V20 H4 Z M10 4 V20", // the conversations pane at the start side
  panel_below: "M4 4 H20 V20 H4 Z M4 14 H20", // 016: a terminal pane opened below
  zoom: "M4 9 V4 H9 M15 4 H20 V9 M4 15 V20 H9 M20 15 V20 H15", // 016: a pane fills the terminal area
  bolt: "M13 3 L5 14 H12 L11 21 L19 10 H12 Z",
  image: "M4 5 H20 V19 H4 Z M9 8.5 A1.5 1.5 0 1 1 8.99 8.5 Z M20 15 L15 10 L5 19",
  lock: "M6 11 H18 V20 H6 Z M8.5 11 V8 A3.5 3.5 0 0 1 15.5 8 V11 M12 14.5 V16.5",
  retry: "M20 12 A8 8 0 1 1 17.7 6.3 M20 4 V8 H16",
  compact: "M4 9 H9 V4 M15 4 V9 H20 M4 15 H9 V20 M20 15 H15 V20",
  restart: "M4 12 A8 8 0 1 0 6.3 6.3 M4 4 V8 H8",
  copy: "M9 9 H20 V20 H9 Z M15 9 V4 H4 V15 H9",
  video: "M4 6 H15 V18 H4 Z M15 10.5 L20 7.5 V16.5 L15 13.5",
  audio: "M4 9.5 H8 L13 5.5 V18.5 L8 14.5 H4 Z M16.5 9 A4 4 0 0 1 16.5 15",
  file: "M6 3 H14 L18 7 V21 H6 Z M13.5 3 V7.5 H18",
  download: "M12 4 V15 M7 10.5 L12 15.5 L17 10.5 M5 20 H19",
  task_open: "M5 5 H19 V19 H5 Z",
  task_done: "M5 5 H19 V19 H5 Z M8.5 12 L11 14.5 L15.5 9.5",
  pull_request: "M7 5.5 A1.5 1.5 0 1 1 6.99 5.5 Z M7 18.5 A1.5 1.5 0 1 1 6.99 18.5 Z M17 18.5 A1.5 1.5 0 1 1 16.99 18.5 Z M7 7 V17 M17 17 V9 A3 3 0 0 0 14 6 H10 M12 4 L10 6 L12 8",
  memory: "M7 4 H17 V20 H7 Z M10 8 H14 M10 12 H14 M10 16 H12 M4 8 H7 M4 12 H7 M4 16 H7 M17 8 H20 M17 12 H20 M17 16 H20",
  shell: "M4 5 H20 V19 H4 Z M7.5 9.5 L10.5 12 L7.5 14.5 M12.5 15 H16.5 M4 8 H20",
  check_passing: "M12 3.5 A8.5 8.5 0 1 1 11.99 3.5 Z M8 12.5 L11 15.5 L16.5 9.5",
  check_failing: "M12 3.5 A8.5 8.5 0 1 1 11.99 3.5 Z M9 9 L15 15 M15 9 L9 15",
  check_pending: "M12 3.5 A8.5 8.5 0 1 1 11.99 3.5 Z M12 7.5 V12 L15 14",
  check_none: "M12 3.5 A8.5 8.5 0 1 1 11.99 3.5 Z M8.5 12 H15.5",
  check_unknown: "M12 3.5 A8.5 8.5 0 1 1 11.99 3.5 Z M9.5 9.5 A2.5 2.5 0 1 1 12 12 V13.5 M12 16.5 H12.01",
  usage: "M4 20 H20 M7 16.5 V11 M12 16.5 V5 M17 16.5 V8.5",
  text_down: "M3 19 L8 6 L13 19 M4.8 14.5 H11.2 M15.5 12.5 H21",
  text_up: "M3 19 L8 6 L13 19 M4.8 14.5 H11.2 M15.5 12.5 H21 M18.25 9.75 V15.25",
  info: "M12 3.5 A8.5 8.5 0 1 1 11.99 3.5 Z M12 11 V16.5 M12 7.5 H12.01",
  check: "M5 12.5 L10 17.5 L19 7.5", // 010: the chosen palette swatch
  move: "M12 3 V21 M3 12 H21 M9 6 L12 3 L15 6 M9 18 L12 21 L15 18 M6 9 L3 12 L6 15 M18 9 L21 12 L18 15", // the floating terminal's grip
  expand: "M6 9 L12 15 L18 9", // 011: an open fold (a folded one shows "forward", mirrored)
} as const;

export type IconName = keyof typeof PATHS;

const MIRRORED: ReadonlySet<IconName> = new Set<IconName>(["back", "forward", "send", "open_app", "panel", "rail"]);

export function Icon({ name, size = 20 }: { name: IconName; size?: number }) {
  return (
    <svg
      className={MIRRORED.has(name) ? "icon mirror" : "icon"}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      aria-hidden="true"
      focusable="false"
    >
      <path d={PATHS[name]} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
