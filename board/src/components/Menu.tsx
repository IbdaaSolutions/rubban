import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

// A small disclosure menu: a button that opens a panel of controls. Escape and a click outside
// close it, and focus returns to the button. Used for the account menu and thread actions.
export function Menu({
  label,
  button,
  children,
  align = "end",
  triggerRef,
  openOn,
}: {
  label: string;
  button: ReactNode;
  children: (close: () => void) => ReactNode;
  align?: "start" | "end";
  // The menu's button, for a dialog opened from the menu to return focus to when it closes.
  triggerRef?: RefObject<HTMLButtonElement | null>;
  /** A window event that opens it from elsewhere (the icon navigation's Settings, 005). */
  openOn?: string;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const own = useRef<HTMLButtonElement>(null);
  const trigger = triggerRef ?? own;
  const wasOpen = useRef(false);
  const panel = useRef<HTMLDivElement>(null);
  const close = () => setOpen(false);

  // The panel never runs past the bottom of the visible screen (a foldable, a short laptop, a
  // phone's keyboard): it gets the room below its top and scrolls inside itself (app.css).
  useLayoutEffect(() => {
    const el = panel.current;
    if (!open || !el) return;
    const fit = () => {
      const vv = window.visualViewport; // the visible part, in the same coordinates as the rect
      const bottom = vv ? vv.offsetTop + vv.height : window.innerHeight;
      el.style.maxBlockSize = `${Math.max(160, bottom - el.getBoundingClientRect().top - 8)}px`;
    };
    fit();
    window.addEventListener("resize", fit);
    window.visualViewport?.addEventListener("resize", fit);
    window.visualViewport?.addEventListener("scroll", fit);
    return () => {
      window.removeEventListener("resize", fit);
      window.visualViewport?.removeEventListener("resize", fit);
      window.visualViewport?.removeEventListener("scroll", fit);
    };
  }, [open]);

  useEffect(() => {
    if (!openOn) return;
    const open = () => {
      setOpen(true);
      trigger.current?.focus();
    };
    window.addEventListener(openOn, open);
    return () => window.removeEventListener(openOn, open);
  }, [openOn, trigger]);

  // Focus returns to the button whenever the menu closes.
  useEffect(() => {
    if (wasOpen.current && !open) trigger.current?.focus();
    wasOpen.current = open;
  }, [open, trigger]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (root.current && !root.current.contains(e.target as Node))
        setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault(); // handled: one Escape closes one layer, the topmost
        close();
      }
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey, true); // capture: before layers below it
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open]);

  return (
    <div className="menu" ref={root}>
      <button
        ref={trigger}
        type="button"
        className="button button-quiet"
        aria-expanded={open}
        aria-controls={id}
        aria-label={label}
        onClick={() => setOpen((o) => !o)}
      >
        {button}
      </button>
      {open && (
        <div
          ref={panel}
          id={id}
          className={`menu-panel menu-${align}`}
          role="group"
          aria-label={label}
        >
          {children(close)}
        </div>
      )}
    </div>
  );
}
