import { useTranslation } from "react-i18next";

// The one "Back" link (akhiq T090 cycle 5). "‹" is a bidi-mirrored character: the browser
// already draws it pointing the reading way back in right-to-left text, so it is never flipped
// again in CSS.
export function BackLink({ className = "" }: { className?: string }) {
  const { t } = useTranslation();
  return (
    <a className={`button button-quiet back-link ${className}`.trim()} href="#/">
      <span aria-hidden="true">‹</span> {t("thread.back")}
    </a>
  );
}
