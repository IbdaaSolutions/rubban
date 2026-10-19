// A command shows every character it holds: invisible and direction-changing ones (which
// could make it read as something else) appear as their code points, e.g. <U+202E>.
const HIDDEN = /[\p{Cf}\p{Co}\p{Cn}\p{Zl}\p{Zp}]|[^\P{Cc}\n]/gu;
export function visible(command: string): string {
  return command.replace(HIDDEN, (c) => `<U+${(c.codePointAt(0) ?? 0).toString(16).toUpperCase().padStart(4, "0")}>`);
}
