import { useTranslation } from "react-i18next";

import { Icon, type IconName } from "../components/Icon";
import { countOptions, formatCount } from "../components/numbers";
import { ROOM, useLive } from "./live";
import { useNeedsYouCount } from "./needsCount";
import { href, type Route } from "./router";

// The phone's sections (005 FR-001, FR-025): Needs you (across projects, with its count), Team
// (the project's deck), Lead (its room) and More. Each at least 44px tall.
export function BottomTabs({ route }: { route: Route }) {
  const { t, i18n } = useTranslation();
  const { projects, project } = useLive();
  const here = project ?? projects?.[0]?.project ?? null;
  const count = useNeedsYouCount() ?? 0; // the header's count too (010 FR-014); none until known
  const tab = (name: IconName, label: string, to: string, current: boolean, badge?: number) => (
    <a className="bottom-tab" href={to} aria-current={current ? "page" : undefined}>
      <span className="bottom-icon">
        <Icon name={name} size={22} />
        {badge ? (
          <span className="count count-attention" aria-hidden="true">
            {formatCount(badge, i18n.language)}
          </span>
        ) : null}
      </span>
      <span>{label}</span>
      {badge ? <span className="visually-hidden">{t("header.needs_you", countOptions(badge, i18n.language))}</span> : null}
    </a>
  );
  const lead = route.name === "thread" && route.thread === ROOM;
  return (
    <nav className="bottom-tabs" aria-label={t("bottom.label")}>
      {tab("flag", t("nav.needs_you"), "/", route.name === "home" || route.name === "queue", count)}
      {here && tab("team", t("deck.team"), href({ name: "list", project: here }), route.name === "list")}
      {here && tab("lead", t("bottom.lead"), href({ name: "thread", project: here, thread: ROOM, terminal: false }), lead)}
      {tab("more", t("more.title"), "/-/more", route.name === "more" || route.name === "usage")}
    </nav>
  );
}
