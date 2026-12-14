import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { SettingsFrame } from "../components/SettingsFrame";
import { BackLink } from "../components/BackLink";
import { api, ApiError } from "../api";

type UserRow = { id: string; username: string; display_name: string; is_owner: boolean };

// User management for the owner, in the main pane (/-/users).
export function Users() {
  const { t } = useTranslation();
  const [users, setUsers] = useState<UserRow[]>([]);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  const fail = useCallback(
    (err: unknown) => {
      const code = err instanceof ApiError ? err.code : "unknown_error";
      const min = err instanceof ApiError ? err.params.min : undefined;
      setMessage(t(`errors.${code}`, { count: Number(min ?? 0), defaultValue: t("errors.unknown_error") }));
    },
    [t],
  );
  // A list that could not load says so, never an empty table (akhiq T090 cycle 5).
  const load = useCallback(() => {
    api.users().then((r) => setUsers(r.users), fail);
  }, [fail]);
  useEffect(load, [load]);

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
    <SettingsFrame titleId="users-title" title={t("users.title")} back={<BackLink />} head={message && <p role="status">{message}</p>}>
      <div className="frame-card">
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
                  <bdi>{u.username}</bdi> {u.is_owner && <span className="chip chip-static">{t("users.owner_badge")}</span>}
                </td>
                <td>
                  <div className="table-actions">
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
                            className="button button-danger"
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
                        <button type="button" className="button button-danger" onClick={() => setConfirming(u.id)}>
                          {t("users.remove")}
                        </button>
                      )}
                    </>
                  )}
                </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <form onSubmit={add} className="frame-card frame-form" aria-labelledby="users-add-title">
        <h2 id="users-add-title">{t("users.add_title")}</h2>
        <div className="field">
          <label htmlFor="new-user">{t("auth.username")}</label>
          <input id="new-user" dir="ltr" value={username} onChange={(e) => setUsername(e.target.value)} required />
        </div>
        <div className="field">
          <label htmlFor="new-pass">{t("auth.password")}</label>
          <input id="new-pass" type="password" dir="ltr" autoComplete="new-password" minLength={12} value={password} onChange={(e) => setPassword(e.target.value)} required />
        </div>
        <div className="action-buttons">
          <button type="submit" className="button button-primary">
            {t("users.add")}
          </button>
        </div>
      </form>
    </SettingsFrame>
  );
}
