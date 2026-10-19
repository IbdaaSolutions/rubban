import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError } from "../api";
import { Ltr } from "../components/Ltr";

type UserRow = { id: string; username: string; display_name: string; is_owner: boolean };

export function Users({ onBack }: { onBack: () => void }) {
  const { t } = useTranslation();
  const [users, setUsers] = useState<UserRow[]>([]);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  const load = useCallback(() => {
    api.users().then((r) => setUsers(r.users), () => setUsers([]));
  }, []);
  useEffect(load, [load]);

  const fail = (err: unknown) => {
    const code = err instanceof ApiError ? err.code : "unknown_error";
    const min = err instanceof ApiError ? err.params.min : undefined;
    setMessage(t(`errors.${code}`, { count: Number(min ?? 0), defaultValue: t("errors.unknown_error") }));
  };

  const add = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await api.addUser(username, password);
      setMessage(t("users.added", { name: username }));
      setUsername("");
      setPassword("");
      load();
    } catch (err) {
      fail(err);
    }
  };

  return (
    <main className="lanes">
      <section className="panel panel-wide">
        <button type="button" className="button" onClick={onBack}>
          {t("terminal.back")}
        </button>
        <h1>{t("users.title")}</h1>
        {message && <p role="status">{message}</p>}
        <table className="table">
          <thead>
            <tr>
              <th scope="col">{t("auth.username")}</th>
              <th scope="col">{t("users.actions")}</th>
            </tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>
                  <Ltr value={u.username} /> {u.is_owner && t("users.owner")}
                </td>
                <td>
                  {!u.is_owner && (
                    <>
                      <button type="button" className="button" onClick={() => api.revokeUser(u.id).then(() => setMessage(t("users.revoked", { name: u.username })), fail)}>
                        {t("users.revoke")}
                      </button>{" "}
                      {confirming === u.id ? (
                        <span role="group" aria-label={t("users.confirm_remove", { name: u.username })}>
                          <span className="card-meta">{t("users.confirm_remove", { name: u.username })}</span>{" "}
                          <button
                            type="button"
                            className="button button-primary"
                            onClick={() =>
                              api.removeUser(u.id).then(() => {
                                setConfirming(null);
                                setMessage(t("users.removed", { name: u.username }));
                                load();
                              }, fail)
                            }
                          >
                            {t("users.remove")}
                          </button>{" "}
                          <button type="button" className="button" onClick={() => setConfirming(null)}>
                            {t("action.cancel")}
                          </button>
                        </span>
                      ) : (
                        <button type="button" className="button" onClick={() => setConfirming(u.id)}>
                          {t("users.remove")}
                        </button>
                      )}
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <form onSubmit={add} className="section-gap">
          <h2>{t("users.add_title")}</h2>
          <div className="field">
            <label htmlFor="new-user">{t("auth.username")}</label>
            <input id="new-user" dir="ltr" value={username} onChange={(e) => setUsername(e.target.value)} required />
          </div>
          <div className="field">
            <label htmlFor="new-pass">{t("auth.password")}</label>
            <input id="new-pass" type="password" dir="ltr" autoComplete="new-password" minLength={12} value={password} onChange={(e) => setPassword(e.target.value)} required />
          </div>
          <button type="submit" className="button button-primary">
            {t("users.add")}
          </button>
        </form>
      </section>
    </main>
  );
}
