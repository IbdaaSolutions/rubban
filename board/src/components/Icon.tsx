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
} as const;

export type IconName = keyof typeof PATHS;

const MIRRORED: ReadonlySet<IconName> = new Set<IconName>(["back", "forward", "send", "open_app", "panel"]);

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
