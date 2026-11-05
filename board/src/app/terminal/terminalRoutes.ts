/** A session's terminal, or a partner shell's, by its card. The same card is the same terminal
 *  wherever it shows. */
export function cardTerminal(id: string): { key: string; path: string } {
  return { key: `card:${id}`, path: `/term/${encodeURIComponent(id)}/ws` };
}
