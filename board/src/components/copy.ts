// Copying text to the clipboard (004 US5; 019 code blocks). The clipboard API exists only in a
// secure context (https or localhost), so a board opened over plain http from another device
// copies through a selected, off-screen text box.

function copyBySelection(text: string, back: HTMLElement): boolean {
  const box = document.createElement("textarea");
  box.value = text;
  box.setAttribute("readonly", "");
  box.className = "copy-scratch";
  document.body.append(box);
  box.select();
  box.setSelectionRange(0, text.length); // iOS Safari selects nothing with select() alone
  let done: boolean;
  try {
    done = document.execCommand("copy");
  } catch {
    done = false;
  }
  box.remove();
  back.focus();
  return done;
}

/** ``text`` copied exactly; ``back`` gets focus again if the fallback had to take it. */
export function copyText(text: string, back: HTMLElement): Promise<boolean> {
  const clipboard = typeof navigator === "undefined" ? undefined : navigator.clipboard;
  if (!clipboard) return Promise.resolve(copyBySelection(text, back));
  return clipboard.writeText(text).then(
    () => true,
    () => copyBySelection(text, back),
  );
}
