import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type About } from "../api";
import { useLive } from "./live";

// The app footer (005 FR-024): whether the board is connected, Rubban's version, and Claude
// Code's with whether it meets the recorded minimum (the existing version check).
export function useAbout(): About | null {
  const [about, setAbout] = useState<About | null>(null);
  useEffect(() => {
    api.about().then(setAbout, () => setAbout(null));
  }, []);
  return about;
}

export function Versions({ about }: { about: About | null }) {
  const { t } = useTranslation();
  if (!about) return null;
  const c = about.claude;
  return (
    <>
      <span>{t("footer.rubban", { version: about.rubban })}</span>
      <span>
        {c.version === null
          ? t("footer.claude_unknown")
          : t(c.meets === false ? "footer.claude_below" : "footer.claude_meets", { version: c.version, minimum: c.minimum })}
      </span>
    </>
  );
}

export function Connection() {
  const { t } = useTranslation();
  const { online } = useLive();
  return (
    <span className={`footer-conn ${online ? "status-ready_to_review" : "status-waiting_on_me"}`} role="status">
      <span className="footer-dot" aria-hidden="true" />
      {online ? t("footer.connected") : t("header.reconnecting")}
    </span>
  );
}

export function AppFooter() {
  const { t } = useTranslation();
  const about = useAbout();
  return (
    <footer className="app-footer" aria-label={t("footer.versions")}>
      <Connection />
      <Versions about={about} />
    </footer>
  );
}
