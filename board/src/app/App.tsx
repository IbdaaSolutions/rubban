import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, setCsrf, type CardData, type Me } from "../api";
import { setLanguage, pickLocale } from "../i18n";
import { Board } from "./Board";
import { Login } from "./Login";
import { Terminal } from "./Terminal";
import { applyTheme } from "./theme";
import { Users } from "./Users";

type View = { name: "board" } | { name: "terminal"; card: CardData } | { name: "users" };

export function App() {
  const { t } = useTranslation();
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const [view, setView] = useState<View>({ name: "board" });

  const loadMe = useCallback(() => {
    api.me().then(
      async (m) => {
        setCsrf(m.csrf);
        applyTheme(m.theme);
        await setLanguage(pickLocale(m.locale));
        setMe(m);
      },
      () => setMe(null),
    );
  }, []);

  useEffect(() => {
    loadMe();
    const signedOut = () => {
      setCsrf(null);
      setMe(null);
      setView({ name: "board" });
    };
    window.addEventListener("rubban:signed-out", signedOut);
    return () => window.removeEventListener("rubban:signed-out", signedOut);
  }, [loadMe]);

  if (me === undefined) return <p className="center">{t("board.loading")}</p>;
  if (me === null) return <Login onSignedIn={loadMe} />;
  if (view.name === "terminal") return <Terminal card={view.card} onBack={() => setView({ name: "board" })} />;
  if (view.name === "users") return <Users onBack={() => setView({ name: "board" })} />;
  return <Board me={me} onTerminal={(card) => setView({ name: "terminal", card })} onUsers={() => setView({ name: "users" })} />;
}
