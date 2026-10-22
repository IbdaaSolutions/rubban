import { useCallback, useSyncExternalStore } from "react";

// One clock for every age on the board that moves on by itself (a turn's elapsed time, "not
// refreshed for…", the plan windows, the cards' ages): one timer per period, however many views
// read it, started with the first and stopped with the last. A view re-renders on each tick and
// reads its own clock (the service's, through useLive().serviceNow) then.

type Clock = { tick: number; timer: number | null; listeners: Set<() => void> };
const clocks = new Map<number, Clock>();

function clockOf(ms: number): Clock {
  let c = clocks.get(ms);
  if (!c) {
    c = { tick: 0, timer: null, listeners: new Set() };
    clocks.set(ms, c);
  }
  return c;
}

/** A number that goes up every ``ms`` while ``on`` (0 while off): a dependency for what ages. */
export function useTicker(ms: number, on = true): number {
  const subscribe = useCallback(
    (listener: () => void) => {
      if (!on) return () => undefined;
      const c = clockOf(ms);
      c.listeners.add(listener);
      if (c.timer === null)
        c.timer = window.setInterval(() => {
          c.tick += 1;
          c.listeners.forEach((l) => l());
        }, ms);
      return () => {
        c.listeners.delete(listener);
        if (c.listeners.size === 0 && c.timer !== null) {
          window.clearInterval(c.timer);
          c.timer = null;
        }
      };
    },
    [ms, on],
  );
  return useSyncExternalStore(subscribe, () => (on ? clockOf(ms).tick : 0));
}
