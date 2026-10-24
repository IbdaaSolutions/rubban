import type { Ref } from "react";
import { useTranslation } from "react-i18next";

// The "type it again" box under a new password (012 FR-007). The form owns the value and decides
// when the mismatch is said (after the box is left, or on a refused submit); this only shows it,
// in words, tied to the box (aria-invalid, aria-describedby), never by colour alone (XII). The
// value stays in the browser: no form ever sends it.

export function ConfirmPassword({
  id,
  value,
  onChange,
  onBlur,
  mismatch,
  inputRef,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  onBlur: () => void;
  mismatch: boolean;
  inputRef?: Ref<HTMLInputElement>;
}) {
  const { t } = useTranslation();
  const errorId = `${id}-error`;
  return (
    <div className="field">
      <label htmlFor={id}>{t("auth.confirm_password")}</label>
      <input
        id={id}
        ref={inputRef}
        type="password"
        autoComplete="new-password"
        dir="ltr"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onBlur={(e) => {
          // Leaving for the form's own submit button is not leaving: the submit says the mismatch
          // and moves focus back. Said here, the error would push the button away mid-click.
          const to = e.relatedTarget;
          if (to instanceof HTMLButtonElement && to.type === "submit" && to.form === e.currentTarget.form) return;
          onBlur();
        }}
        aria-invalid={mismatch || undefined}
        aria-describedby={mismatch ? errorId : undefined}
        required
      />
      {mismatch && (
        <span id={errorId} className="field-error">
          {t("auth.password_mismatch")}
        </span>
      )}
    </div>
  );
}
