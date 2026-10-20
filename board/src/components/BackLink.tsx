import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

// The one "Back" link (akhiq T090 cycle 5). "‹" is a bidi-mirrored character: the browser
// already draws it pointing the reading way back in right-to-left text, so it is never flipped
// again in CSS. By default it leads to the conversation list; history views pass their own
// destination and its name.
export function BackLink({
  className = "",
  href = "#/",
  children,
}: {
  className?: string;
  href?: string;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <a className={`button button-quiet back-link ${className}`.trim()} href={href}>
      <span aria-hidden="true">‹</span> {children ?? t("thread.back")}
    </a>
  );
}
