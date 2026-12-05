import { useId } from "react";
import { useTranslation } from "react-i18next";

const CHOICES: { value: boolean | null; key: string }[] = [
  { value: null, key: "lead_add.follow_server" },
  { value: true, key: "settings_project.lead_may_add" },
  { value: false, key: "lead_add.ask" },
];

/** A project's "Lead may add agents": as the server says (null), without asking, or ask first.
 *  `server` is the server's own setting when this viewer may read it, shown beside "as the
 *  server says" so the owner sees what that means now. Never worded like a permission mode. */
export function LeadAddChoice({
  value,
  onChange,
  server,
  disabled = false,
  describedBy,
}: {
  value: boolean | null;
  onChange: (value: boolean | null) => void;
  server?: boolean;
  disabled?: boolean;
  describedBy?: string;
}) {
  const { t } = useTranslation();
  const name = useId();
  return (
    <fieldset className="choices" disabled={disabled} aria-describedby={describedBy}>
      <legend className="choices-legend">{t("lead_add.legend")}</legend>
      {CHOICES.map((c) => (
        <label key={String(c.value)} className="choice">
          <input type="radio" name={name} checked={value === c.value} onChange={() => onChange(c.value)} />
          <span>
            <span>{t(c.key)}</span>
            {c.value === null && server !== undefined && (
              <span className="choice-hint">{t(server ? "lead_add.server_now_on" : "lead_add.server_now_off")}</span>
            )}
          </span>
        </label>
      ))}
    </fieldset>
  );
}
