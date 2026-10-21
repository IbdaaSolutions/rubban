import { useId, useMemo, type ComponentPropsWithoutRef, type JSX, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import ReactMarkdown, { type Components, type ExtraProps, type Options } from "react-markdown";
import remarkGfm from "remark-gfm";

import { Icon } from "./Icon";

// An agent's reply rendered as Markdown (004 US5, research P2 and P5.6/P5.9). React elements
// only, never innerHTML. Raw HTML stays visible as escaped text (react-markdown's default
// without skipHtml or rehype-raw). Rendering changes no characters of the stored reply (XI).

const ALLOWED = new Set(["http:", "https:", "mailto:"]);
// Control characters, whitespace and invisible format characters (zero-width, bidi controls,
// BOM): stripped before the scheme is read, so "java\tscript:" cannot hide its scheme.
// eslint-disable-next-line no-control-regex
const INVISIBLE = /[\u0000-\u0020\u007f-\u00a0\u00ad\u1680\u180e\u2000-\u200f\u2028-\u202f\u205f-\u2064\u3000\ufeff]/g;
const SCHEME = /^([a-z][a-z0-9+.-]*):/i;
// A footnote's own same-document anchors (remark-gfm, under this reply's prefix): the reference
// and its way back. No other fragment, so a reply cannot link into the board's own page.
const FOOTNOTE = /^#user-content-(?:[a-z0-9]+-)?fn(?:ref)?-[^\s#"'<>]+$/i;

/** The one URL policy for links and image-derived links (P5.9): the address with control and
 *  whitespace characters removed when its scheme is http, https or mailto; null otherwise
 *  (relative, protocol-relative, encoded or any other scheme). A footnote's own same-document
 *  anchor ("#user-content-fn-1", "#user-content-fnref-1") is kept as it is. */
export function safeUrl(raw: string): string | null {
  const url = raw.replace(INVISIBLE, "");
  if (FOOTNOTE.test(url)) return url;
  const scheme = SCHEME.exec(url)?.[1];
  if (!scheme) return null; // relative, "//host", "&#106;avascript:", "%6aavascript:"
  if (!ALLOWED.has(`${scheme.toLowerCase()}:`)) return null;
  try {
    if (!ALLOWED.has(new URL(url).protocol)) return null;
  } catch {
    return null;
  }
  return url;
}

// react-markdown keeps an empty href for a refused destination; the anchor then renders as text.
const urlTransform = (url: string): string => safeUrl(url) ?? "";

type Props<T extends keyof JSX.IntrinsicElements> = ComponentPropsWithoutRef<T> & ExtraProps;

/** The element's own props, without react-markdown's syntax-tree node (never a DOM attribute). */
function own<T extends ExtraProps>(props: T): Omit<T, "node"> {
  const rest = { ...props };
  delete rest.node;
  return rest;
}

function Anchor({ href, children, own: attrs }: { href?: string; children?: ReactNode; own?: Omit<Props<"a">, "node"> }) {
  const safe = href ? safeUrl(href) : null;
  if (!safe) return <span className="md-refused">{children}</span>;
  if (safe.startsWith("#"))
    // a footnote, in this reply: keeps its id and its label ("Back to reference 1")
    return (
      <a {...attrs} href={safe} target={undefined} rel={undefined}>
        {children}
      </a>
    );
  return (
    <a href={safe} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

// Headings sit under the thread's own heading (h1 there), so a reply's h1 becomes h4 and so on.
const heading =
  (Tag: "h4" | "h5" | "h6") =>
  (props: Props<"h1">) => <Tag dir="auto" {...own(props)} />;

const COMPONENTS: Components = {
  a: (props: Props<"a">) => (
    <Anchor href={props.href} own={own(props)}>
      {props.children}
    </Anchor>
  ),
  // A task list item's box: a glyph that says done or not done in words, never a raw disabled
  // checkbox with no name.
  input: ({ type, checked }: Props<"input">) => (type === "checkbox" ? <TaskBox done={checked === true} /> : null),
  // Never loaded (no third-party fetch, VIII): the alt text, linked only when safe.
  img: ({ src, alt }: Props<"img">) => {
    const text = alt ?? "";
    const href = typeof src === "string" ? src : undefined;
    if (!href || !safeUrl(href)) return text ? <span className="md-image">{text}</span> : null;
    return <Anchor href={href}>{text || <bdi dir="ltr">{href}</bdi>}</Anchor>;
  },
  code: (props: Props<"code">) => <code dir="ltr" {...own(props)} />,
  // Focusable so a keyboard can scroll a wide block.
  pre: (props: Props<"pre">) => <pre dir="ltr" tabIndex={0} {...own(props)} />,
  p: (props: Props<"p">) => <p dir="auto" {...own(props)} />,
  li: (props: Props<"li">) => <li dir="auto" {...own(props)} />,
  blockquote: (props: Props<"blockquote">) => <blockquote dir="auto" {...own(props)} />,
  h1: heading("h4"),
  h2: heading("h5"),
  h3: heading("h6"),
  h4: heading("h6"),
  h5: heading("h6"),
  h6: heading("h6"),
  table: (props: Props<"table">) => (
    <div className="md-table" tabIndex={0}>
      <table {...own(props)} />
    </div>
  ),
};

function TaskBox({ done }: { done: boolean }) {
  const { t } = useTranslation();
  return (
    <span className={done ? "md-task is-done" : "md-task"} role="img" aria-label={t(done ? "markdown.task_done" : "markdown.task_open")}>
      <Icon name={done ? "task_done" : "task_open"} size={16} />
    </span>
  );
}

type Hast = { type: string; tagName?: string; properties?: Record<string, unknown>; children?: Hast[] };

/** remark-gfm gives every reply's footnote heading the same id ("footnote-label") and the
 *  screen-reader class "sr-only": this reply's own id instead, and the board's hidden class. */
const footnoteLabel = (id: string) => () => (tree: Hast) => {
  const walk = (node: Hast) => {
    const p = node.properties;
    if (p) {
      if (p.id === "footnote-label") {
        p.id = id;
        p.className = ["visually-hidden"];
      }
      if (Array.isArray(p.ariaDescribedBy)) p.ariaDescribedBy = p.ariaDescribedBy.map((v) => (v === "footnote-label" ? id : v));
    }
    node.children?.forEach(walk);
  };
  walk(tree);
};

export function Markdown({ text }: { text: string }) {
  const { t, i18n } = useTranslation();
  // One prefix per reply, so two replies' footnotes never share an id.
  const prefix = `user-content-${useId().replace(/[^a-z0-9]/gi, "").toLowerCase()}-`;
  const options = useMemo((): Pick<Options, "remarkRehypeOptions" | "rehypePlugins"> => {
    const n = (i: number) => new Intl.NumberFormat(i18n.language).format(i);
    return {
      remarkRehypeOptions: {
        clobberPrefix: prefix,
        // The way back from a note, as a glyph that turns with the note's direction.
        footnoteBackContent: (_ref, again) => [
          { type: "element", tagName: "span", properties: { className: ["md-backref"] }, children: [{ type: "text", value: "\u21a9" }] },
          ...(again > 1 ? [{ type: "element" as const, tagName: "sup", properties: {}, children: [{ type: "text" as const, value: n(again) }] }] : []),
        ],
        footnoteLabel: t("markdown.footnotes"),
        footnoteBackLabel: (ref, again) => t("markdown.back_to_reference", { n: again > 1 ? `${n(ref + 1)}-${n(again)}` : n(ref + 1) }),
      },
      rehypePlugins: [footnoteLabel(`${prefix}footnote-label`)],
    };
  }, [t, i18n.language, prefix]);
  return (
    <div className="markdown">
      <ReactMarkdown remarkPlugins={[remarkGfm]} {...options} urlTransform={urlTransform} components={COMPONENTS}>
        {text}
      </ReactMarkdown>
    </div>
  );
}
