// 010 review (Codex P2): preference writes (theme, language, palette, comic style) go one at a time, in the
// order they were made, and only the newest of each waits. Pressing Slate then Tide quickly sends
// Slate, then Tide once Slate has answered: the saved choice is always the last one pressed, never
// whichever request the network happened to finish last.
//
// Failure is kept per field: a request that fails marks each field it carried as unsaved, and only
// a later request that carries that same field and succeeds clears it. A theme saved after a failed
// palette write leaves the palette unsaved (010 review, Codex P2), so "unsaved" is never dropped
// for a choice the service never stored (Constitution V).
//
// 014 FR-013: the settle callback hears which fields are unsaved (empty: all saved), so the board
// can say what was not saved and send exactly those again.

export type PrefChange = { theme?: string; locale?: string; palette?: string; comic?: boolean; halo?: boolean };
export type Field = keyof PrefChange;

/** A writer over ``send``. ``write`` merges a change into the next request; ``onSettled`` hears
 *  the fields not saved so far, once nothing is waiting: a fresh set each time, so React state
 *  holding it always sees a change. */
export function prefWriter(send: (change: PrefChange) => Promise<unknown>, onSettled: (failed: ReadonlySet<Field>) => void) {
  let pending: PrefChange | null = null;
  let busy = false;
  const failed = new Set<Field>();
  const fields = (change: PrefChange): Field[] => (Object.keys(change) as Field[]).filter((k) => change[k] !== undefined);
  const flush = (): void => {
    if (pending === null) {
      busy = false;
      onSettled(new Set(failed));
      return;
    }
    busy = true;
    const change = pending;
    pending = null;
    send(change).then(
      () => {
        for (const f of fields(change)) failed.delete(f);
        flush();
      },
      () => {
        for (const f of fields(change)) failed.add(f);
        flush();
      },
    );
  };
  return {
    write(change: PrefChange): void {
      pending = { ...(pending ?? {}), ...change };
      if (!busy) flush();
    },
  };
}
