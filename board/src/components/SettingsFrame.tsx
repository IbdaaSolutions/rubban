import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

/** A page section the section list links to: its element's id and its title's key. */
export interface FrameSection {
  anchor: string;
  title: string;
}

/** The one frame every settings page uses: a centred column capped for reading, the back link,
 *  a head (title, a soft lede, then whatever the page says about itself) and its cards. With
 *  `sections`, a list of them sits beside the cards (above them on a narrow screen). */
export function SettingsFrame({
  titleId,
  title,
  lede,
  back,
  head,
  sections,
  className,
  children,
}: {
  titleId: string;
  title: ReactNode;
  lede?: ReactNode;
  back: ReactNode;
  head?: ReactNode;
  sections?: readonly FrameSection[];
  className?: string;
  children: ReactNode;
}) {
  const scroll = useRef<HTMLElement>(null);
  const main = useRef<HTMLDivElement>(null);
  return (
    <section ref={scroll} className="page frame-scroll" aria-labelledby={titleId}>
      <div className={`frame-page${sections?.length ? "" : " frame-solo"}${className ? ` ${className}` : ""}`}>
        {back}
        <header className="frame-head">
          <h1 id={titleId}>{title}</h1>
          {lede && <p className="frame-lede">{lede}</p>}
          {head}
        </header>
        {sections && sections.length > 0 ? (
          <div className="frame-layout">
            <SectionNav sections={sections} scroll={scroll} main={main} />
            <div ref={main} className="frame-main">
              {children}
            </div>
          </div>
        ) : (
          <div ref={main} className="frame-main">
            {children}
          </div>
        )}
      </div>
    </section>
  );
}

/** The list of the page's sections: a link to each, the one in view marked. Links move within
 *  the page (scrolled to and focused), so the page's own address and history stay as they are. */
function SectionNav({
  sections,
  scroll,
  main,
}: {
  sections: readonly FrameSection[];
  scroll: React.RefObject<HTMLElement | null>;
  main: React.RefObject<HTMLDivElement | null>;
}) {
  const { t } = useTranslation();
  const [current, setCurrent] = useState<string>(sections[0]?.anchor ?? "");
  useEffect(() => {
    // The page scrolls inside its own box: the section in view is the last one whose top has
    // passed the top fifth of that box, or the last one once the box is scrolled to its end.
    const box = scroll.current;
    if (!box) return;
    const mark = () => {
      const top = box.getBoundingClientRect().top + box.clientHeight / 5;
      const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 2;
      const present = sections.filter((s) => document.getElementById(s.anchor));
      const passed = present.filter((s) => (document.getElementById(s.anchor)?.getBoundingClientRect().top ?? Infinity) <= top);
      const here = atEnd && box.scrollTop > 0 ? present.at(-1) : (passed.at(-1) ?? present[0]);
      if (here) setCurrent(here.anchor);
    };
    mark();
    box.addEventListener("scroll", mark, { passive: true });
    // Sections may appear once the page's data has come: looked at again when they do.
    const appear = main.current ? new MutationObserver(mark) : null;
    if (main.current) appear?.observe(main.current, { childList: true });
    return () => {
      box.removeEventListener("scroll", mark);
      appear?.disconnect();
    };
  }, [sections, scroll, main]);
  const go = (e: MouseEvent, anchor: string) => {
    e.preventDefault(); // within the page only: the address never takes the anchor
    const el = document.getElementById(anchor);
    if (!el) return;
    el.scrollIntoView({ block: "start" });
    el.focus({ preventScroll: true });
    setCurrent(anchor);
  };
  return (
    <nav className="frame-nav" aria-label={t("settings.nav_label")}>
      <ul>
        {sections.map((s) => (
          <li key={s.anchor}>
            <a href={`#${s.anchor}`} aria-current={current === s.anchor ? "location" : undefined} onClick={(e) => go(e, s.anchor)}>
              {t(s.title)}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
