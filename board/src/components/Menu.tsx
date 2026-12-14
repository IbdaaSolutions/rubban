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
  placement = "down",
  title,
  float = false,
  onOpenChange,
  className,
}: {
  label: string;
  button: ReactNode;
  children: (close: () => void) => ReactNode;
  align?: "start" | "end";
  // The menu's button, for a dialog opened from the menu to return focus to when it closes.
  triggerRef?: RefObject<HTMLButtonElement | null>;
  /** "up": it opens above its button (the sidebar foot). */
  placement?: "down" | "up";
  /** Shown on hover over the button (an icon-only button). */
  title?: string;
  /** Placed over the screen, not inside its box: below or above the button, wherever there is more
   *  room, and kept on screen sideways (a menu in a small terminal pane, TerminalPanes.tsx). */
  float?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** A class for the panel, for a menu laid out on its own (the account menu). */
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const own = useRef<HTMLButtonElement>(null);
  const trigger = triggerRef ?? own;
  const wasOpen = useRef(false);
  const panel = useRef<HTMLDivElement>(null);
  const close = () => setOpen(false);
  const changed = useRef(onOpenChange);
  useEffect(() => {
    changed.current = onOpenChange;
  });
  useEffect(() => {
    if (wasOpen.current !== open) changed.current?.(open);
  }, [open]);

  // The panel never runs past the bottom of the visible screen (a foldable, a short laptop, a
  // phone's keyboard): it gets the room below its top and scrolls inside itself (app.css).
  useLayoutEffect(() => {
    const el = panel.current;
    if (!open || !el) return;
    const fit = () => {
      const vv = window.visualViewport; // the visible part, in the same coordinates as the rect
      const bottom = vv ? vv.offsetTop + vv.height : window.innerHeight;
      const top = vv ? vv.offsetTop : 0;
      const button = trigger.current?.getBoundingClientRect();
      if (float && button) {
        // Measured, then placed: its inline end at the button's, moved in to stay on screen.
        const width = el.offsetWidth;
        const rtl = getComputedStyle(el).direction === "rtl";
        const left = rtl ? button.left : button.right - width;
        el.style.left = `${Math.max(8, Math.min(window.innerWidth - width - 8, left))}px`;
        const below = bottom - button.bottom - 8;
        const above = button.top - top - 8;
        el.style.maxBlockSize = "";
        const height = el.scrollHeight;
        if (below >= height || below >= above) {
          el.style.top = `${button.bottom + 4}px`;
          el.style.maxBlockSize = `${Math.max(0, below)}px`;
        } else {
          el.style.top = `${Math.max(top + 8, button.top - 4 - Math.min(height, above))}px`;
          el.style.maxBlockSize = `${Math.max(0, above)}px`;
        }
        return;
      }
      const rect = el.getBoundingClientRect();
      el.style.maxBlockSize = `${Math.max(160, placement === "up" ? rect.bottom - 8 : bottom - rect.top - 8)}px`;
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
  }, [open, placement, float, trigger]);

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
        title={title}
        onClick={() => setOpen((o) => !o)}
      >
        {button}
      </button>
      {open && (
        <div
          ref={panel}
          id={id}
          className={`menu-panel menu-${align}${placement === "up" ? " menu-up" : ""}${float ? " menu-float" : ""}${className ? ` ${className}` : ""}`}
          role="group"
          aria-label={label}
        >
          {children(close)}
        </div>
      )}
    </div>
  );
}
