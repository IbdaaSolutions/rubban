import { useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, setCsrf } from "../api";
import { ConfirmPassword } from "../components/ConfirmPassword";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { countOptions } from "../components/numbers";
import { href, navigate } from "./router";
import { forgetSetupSecret, setupSecret } from "./setupSecret";
import { MIN_PASSWORD, passwordsMatch } from "./wizardRules";

// The setup link's page (012 US2 step 1, FR-007, FR-007a): the first owner account, and nothing
// else. The secret came in the address's fragment and is already gone from it (setupSecret.ts);
// it is sent once, with the form. On success the owner is signed in, as sign-in does, and the
// wizard follows at /-/new-project. A used, expired or replaced link says how to get a new one
// (`rub up` again, on the host); an existing owner sends everyone to sign in.

type Refusal = "setup_invalid" | "owner_exists" | null;

export function Setup({ onSignedIn }: { onSignedIn: () => Promise<void> }) {
  const { t, i18n } = useTranslation();
  const [secret] = useState(() => setupSecret());
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  // Typed again, checked here, never sent: the request carries only {secret, username, password}.
  const [confirm, setConfirm] = useState("");
  // The mismatch is said once the box is left with something in it, or on a refused submit.
  const [confirmTouched, setConfirmTouched] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refused, setRefused] = useState<Refusal>(secret ? null : "setup_invalid");
  const [busy, setBusy] = useState(false);
  const passwordBox = useRef<HTMLInputElement>(null);
  const confirmBox = useRef<HTMLInputElement>(null);
  const mismatch = confirmTouched && !passwordsMatch(password, confirm);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!secret) return;
    if (!passwordsMatch(password, confirm)) {
      setConfirmTouched(true); // Enter or the button: refused here, said at the box, focus moves there
      confirmBox.current?.focus();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const { csrf } = await api.setupOwner(secret, username, password);
      forgetSetupSecret();
      setCsrf(csrf);
      // Signed in first, then to the wizard: the address changes only once the board knows who is
      // signed in, so the sign-in form never shows for a moment in between (review).
      await onSignedIn();
      navigate(href({ name: "new_project" }), true);
    } catch (err) {
      const code = err instanceof ApiError ? err.code : "unknown_error";
      if (code === "setup_invalid" || code === "owner_exists") {
        forgetSetupSecret();
        setRefused(code);
      } else {
        const params = err instanceof ApiError ? err.params : {};
        const n = Number(params.min ?? params.seconds ?? 0);
        setError(t(`errors.${code}`, { ...countOptions(n, i18n.language), defaultValue: t("errors.unknown_error") }));
      }
      setPassword(""); // never left in the box
      setConfirm("");
      setConfirmTouched(false);
      passwordBox.current?.focus();
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="center setup">
      <div className="panel setup-panel">
        <h1 className="wordmark" id="setup-title">
          {t("app.name")}
        </h1>
        <h2 className="setup-heading">{t("setup.title")}</h2>
        {refused ? (
          <Refused code={refused} />
        ) : (
          <form className="setup-form" onSubmit={submit} aria-labelledby="setup-title">
            <p>{t("setup.intro")}</p>
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
            <div className="field">
              <label htmlFor="setup-username">{t("auth.username")}</label>
              <input
                id="setup-username"
                autoFocus
                autoComplete="username"
                autoCapitalize="none"
                spellCheck={false}
                dir="ltr"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
              />
            </div>
            <div className="field">
              <label htmlFor="setup-password">{t("auth.password")}</label>
              <input
                id="setup-password"
                ref={passwordBox}
                type="password"
                autoComplete="new-password"
                dir="ltr"
                minLength={MIN_PASSWORD}
                aria-describedby="setup-password-hint"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
              <span id="setup-password-hint" className="field-hint">
                {t("setup.password_hint", countOptions(MIN_PASSWORD, i18n.language))}
              </span>
            </div>
            <ConfirmPassword
              id="setup-password-confirm"
              inputRef={confirmBox}
              value={confirm}
              onChange={setConfirm}
              onBlur={() => setConfirmTouched((was) => was || confirm !== "")}
              mismatch={mismatch}
            />
            <button type="submit" className="button button-primary full-width" disabled={busy}>
              {t(busy ? "setup.creating" : "setup.create")}
            </button>
          </form>
        )}
      </div>
    </main>
  );
}

/** Why the link cannot make the account, and the way on: a new link from the host, or sign in. */
function Refused({ code }: { code: Exclude<Refusal, null> }) {
  const { t } = useTranslation();
  const signIn = (
    <a className="button full-width" href="/">
      {t("auth.sign_in")}
    </a>
  );
  if (code === "owner_exists")
    return (
      <div className="setup-refused" role="alert">
        <p>{t("errors.owner_exists")}</p>
        <a className="button button-primary full-width" href="/">
          {t("auth.sign_in")}
        </a>
      </div>
    );
  // A new link from the host, or sign in when an account already exists.
  return (
    <div className="setup-refused" role="alert">
      <p>
        {withIslands(t("errors.setup_invalid", { command: slot("command") }), {
          command: (
            <code className="setup-command">
              <Ltr value="rub up" />
            </code>
          ),
        })}
      </p>
      {signIn}
    </div>
  );
}
