import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-sans/700.css"; // Comic style's bold type (comic.css)
import "@fontsource/ibm-plex-sans-arabic/400.css";
import "@fontsource/ibm-plex-sans-arabic/600.css";
import "@fontsource/ibm-plex-sans-arabic/700.css";
import "./theme/app.css";
import "./theme/deck.css";
import "./theme/phone.css";
import "./theme/quiet.css";
import "./theme/wizard.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./app/App";
import { takeSetupSecret } from "./app/setupSecret";
import { applyDeviceLook } from "./app/deviceLook";
import { applyTerminalOpacity } from "./app/terminalOpacity";
import { initI18n } from "./i18n";

// 012: the setup link's secret leaves the address before anything else runs (setupSecret.ts).
takeSetupSecret();
// 014: this device's terminal window opacity, before any window can open.
applyTerminalOpacity();
// 019: this device's look (width, column, message style, text size, density, motion), before the first paint.
applyDeviceLook();
// another tab's choice: its stores reload on the same event (deviceLook.ts), then it is drawn here too
window.addEventListener("storage", (e) => {
  if (e.key === null || e.key.startsWith("rubban.look.")) queueMicrotask(applyDeviceLook);
});

const root = document.getElementById("root");
if (root) {
  initI18n().then(() => {
    createRoot(root).render(
      <StrictMode>
        <App />
      </StrictMode>,
    );
  });
}
