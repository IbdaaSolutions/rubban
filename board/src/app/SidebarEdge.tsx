import { useTranslation } from "react-i18next";

import { Divider } from "../components/Divider";
import { formatCount } from "../components/numbers";
import { MAIN_MIN, SIDEBAR_DEFAULT, SIDEBAR_MAX, SIDEBAR_MIN, sidebarWidth, useWindowRem } from "./deviceLook";

// 019 US3: the sidebar's inner edge, dragged or moved by keyboard to resize it (FR-009, FR-010).
// Only where the sidebar is a column: a phone's drawer has none (FR-013). The width is in rem, so
// it follows the board's text size; the step is 1rem, 4rem with Shift; Enter resets to 15rem.
export function SidebarEdge({ user, width, onLive }: { user: string; width: number; onLive: (rem: number | null) => void }) {
  const { t, i18n } = useTranslation();
  const max = Math.max(SIDEBAR_MIN, Math.min(SIDEBAR_MAX, useWindowRem() - MAIN_MIN));
  const rem = () => parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
  return (
    <Divider
      className="sidebar-edge"
      axis="inline"
      value={width}
      min={SIDEBAR_MIN}
      max={max}
      step={1}
      bigStep={4}
      reset={SIDEBAR_DEFAULT}
      label={t("sidebar.resize")}
      valueText={(v) => t("sidebar.resize_value", { width: formatCount(Math.round(v * rem()), i18n.language) })}
      fromPointer={(e, rtl) => (rtl ? window.innerWidth - e.clientX : e.clientX) / rem()}
      onLive={onLive}
      onChange={(v) => sidebarWidth(user).set(v)}
    />
  );
}
