import { useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, setCsrf } from "../api";

export function Login({ onSignedIn }: { onSignedIn: () => void }) {
  const { t } = useTranslation();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const passwordBox = useRef<HTMLInputElement>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const { csrf } = await api.login(username, password);
      setCsrf(csrf);
      onSignedIn();
    } catch (err) {
      const code = err instanceof ApiError ? err.code : "unknown_error";
      const seconds = err instanceof ApiError ? err.params.seconds : undefined;
      setError(t(`errors.${code}`, { count: Number(seconds ?? 0), defaultValue: t("errors.unknown_error") }));
      setPassword(""); // a wrong password never lingers in the box
      passwordBox.current?.focus();
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="center">
      <form className="panel" onSubmit={submit} aria-labelledby="signin-title">
        <h1 className="wordmark" id="signin-title">
          {t("app.name")}
        </h1>
        <p>{t("auth.intro")}</p>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="field">
          <label htmlFor="username">{t("auth.username")}</label>
          <input
            id="username"
            autoFocus
            autoComplete="username"
            dir="ltr"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
          />
        </div>
        <div className="field">
          <label htmlFor="password">{t("auth.password")}</label>
          <input
            id="password"
            ref={passwordBox}
            type="password"
            autoComplete="current-password"
            dir="ltr"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </div>
        <button type="submit" className="button button-primary full-width" disabled={busy}>
          {t(busy ? "auth.signing_in" : "auth.sign_in")}
        </button>
      </form>
    </main>
  );
}
