import { go } from "./router";

// 019: Appearance is a settings page of its own (/-/appearance, Appearance.tsx). The account menu
// and the command palette open it with this. Its Back link leads to the conversations, as on the
// other settings pages; the browser's Back returns to where it was opened from.
export function openAppearance(): void {
  go({ name: "appearance" });
}
