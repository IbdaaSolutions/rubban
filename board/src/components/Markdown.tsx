import { useEffect, useId, useMemo, useState, type ComponentPropsWithoutRef, type JSX, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import bash from "highlight.js/lib/languages/bash";
import css from "highlight.js/lib/languages/css";
import go from "highlight.js/lib/languages/go";
import ini from "highlight.js/lib/languages/ini";
import javascript from "highlight.js/lib/languages/javascript";
import json from "highlight.js/lib/languages/json";
import markdown from "highlight.js/lib/languages/markdown";
import python from "highlight.js/lib/languages/python";
import rust from "highlight.js/lib/languages/rust";
import sql from "highlight.js/lib/languages/sql";
import typescript from "highlight.js/lib/languages/typescript";
import xml from "highlight.js/lib/languages/xml";
import yaml from "highlight.js/lib/languages/yaml";
import { createLowlight } from "lowlight";
import ReactMarkdown, { type Components, type ExtraProps, type Options } from "react-markdown";
import remarkGfm from "remark-gfm";

import { copyText } from "./copy";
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
  code: (props: Props<"code">) => <Code {...own(props)} />,
  pre: (props: Props<"pre">) => <CodeBlock node={props.node}>{props.children}</CodeBlock>,
  p: (props: Props<"p">) => <p dir="auto" {...own(props)} />,
  li: (props: Props<"li">) => <li dir="auto" {...own(props)} />,
  blockquote: (props: Props<"blockquote">) => <blockquote dir="auto" {...own(props)} />,
  h1: heading("h4"),
  h2: heading("h5"),
  h3: heading("h6"),
  h4: heading("h6"),
  h5: heading("h6"),
  h6: heading("h6"),
  // 019: a table's direction is its own words' (an English table in an Arabic board is not
  // mirrored); each cell's text keeps its own order too (theme: unicode-bidi plaintext).
  table: (props: Props<"table">) => (
    <div className="md-table" tabIndex={0}>
      <table dir="auto" {...own(props)} />
    </div>
  ),
};

type Hast = { type: string; tagName?: string; value?: string; properties?: Record<string, unknown>; children?: Hast[] };

const textOf = (node: Hast | undefined): string =>
  node ? (node.type === "text" ? (node.value ?? "") : (node.children ?? []).map(textOf).join("")) : "";

/** The fence's language ("```python"), from its code element's class; null without one. */
function languageOf(node: Hast | undefined): string | null {
  const code = node?.children?.find((c) => c.tagName === "code");
  const names = code?.properties?.className;
  const lang = Array.isArray(names) ? names.map(String).find((c) => c.startsWith("language-")) : undefined;
  return lang ? lang.slice("language-".length) : null;
}

/** Inline code, or a fenced block's code. A diff's lines are marked added or removed, by their own
 *  "+" or "-" as well as by colour; every other language is shown as it is. */
function Code({ className, children, ...rest }: Omit<Props<"code">, "node">) {
  if (className?.split(" ").includes("language-diff") && typeof children === "string") {
    const lines = children.replace(/\n$/, "").split("\n");
    return (
      <code dir="ltr" className={className} {...rest}>
        {lines.map((line, i) => (
          <span key={i} className={line.startsWith("+") ? "md-diff-add" : line.startsWith("-") ? "md-diff-del" : undefined}>
            {line || "\u200b" /* an empty line keeps its height */}
          </span>
        ))}
      </code>
    );
  }
  // A fence's code ends with its line break: dropped, so no empty last line shows.
  return (
    <code dir="ltr" className={className} {...rest}>
      {withoutLastBreak(children)}
    </code>
  );
}

/** 019: a fenced block with a head: its language (data, never translated) and Copy, which copies
 *  the code exactly. The block scrolls sideways and is focusable, so a keyboard can scroll it. */
function CodeBlock({ node, children }: { node?: Hast; children?: ReactNode }) {
  const { t } = useTranslation();
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const timer = setTimeout(() => setState("idle"), 2000);
    return () => clearTimeout(timer);
  }, [state]);
  const lang = languageOf(node);
  const copy = (e: MouseEvent<HTMLButtonElement>) => {
    void copyText(textOf(node).replace(/\n$/, ""), e.currentTarget).then((done) => setState(done ? "copied" : "failed"));
  };
  return (
    <div className="md-code">
      <div className="md-code-head">
        {lang && (
          <span className="md-code-lang" dir="ltr">
            {lang}
          </span>
        )}
        <span className="md-code-status" role="status">
          {state === "copied" ? t("markdown.code_copied") : state === "failed" ? t("message.copy_failed") : ""}
        </span>
        <button type="button" className="button button-quiet md-code-copy touch-target" aria-label={t("markdown.copy_code")} onClick={copy}>
          <Icon name="copy" size={14} />
          <span>{t("message.copy")}</span>
        </button>
      </div>
      <pre dir="ltr" tabIndex={0}>
        {children}
      </pre>
    </div>
  );
}

/** A fence's last line break, dropped from its last piece, highlighted or not. */
function withoutLastBreak(children: ReactNode): ReactNode {
  if (typeof children === "string") return children.replace(/\n$/, "");
  if (!Array.isArray(children) || children.length === 0) return children;
  const last: unknown = children[children.length - 1];
  return typeof last === "string" ? [...children.slice(0, -1), last.replace(/\n$/, "")] : children;
}

/** 019: an HTML comment in a reply is a note to no one: hidden, as Markdown readers hide it. Any
 *  other raw HTML stays visible as text (above). */
const dropComments = () => (tree: { children?: unknown[] }) => {
  const walk = (node: { type?: string; value?: string; children?: unknown[] }) => {
    if (!node.children) return;
    node.children = node.children.filter((c) => {
      const n = c as { type?: string; value?: string };
      return !(n.type === "html" && (n.value ?? "").trimStart().startsWith("<!--") && withoutComments(n.value ?? "").trim() === "");
    });
    node.children.forEach((c) => walk(c as typeof node));
  };
  walk(tree);
};

// Letters of the right-to-left scripts (Hebrew, Arabic, Syriac, Thaana, N'Ko and their forms).
const RTL_LETTER = /[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]/;

/** A reply's direction by its first letter outside code, as dir="auto" decides a paragraph's
 *  (dir="auto" on the wrapper cannot: it skips every block that has a direction of its own).
 *  Undefined when it has no letter at all: then the board's own. Text, never a language code. */
/** The text without its `<!-- … -->` comments, in one pass (an unclosed one runs to the end). */
function withoutComments(text: string): string {
  return proseOf(text, false);
}

/** The reply's prose: what is outside its code (fences, inline code) and, with comments, outside its
 *  `<!-- … -->` too. One left-to-right pass where the earliest opener wins, so a "<!--" inside code is
 *  code and a fence inside a comment is comment; each opener's next place is looked up only once
 *  passed, so a long reply is read in one go. */
function proseOf(text: string, dropCode: boolean): string {
  const openers = dropCode ? ["```", "`", "<!--"] : ["<!--"];
  const next = new Map<string, number>(openers.map((o) => [o, text.indexOf(o)]));
  let out = "";
  let at = 0;
  for (;;) {
    let first: string | null = null;
    let where = Infinity;
    for (const o of openers) {
      let n = next.get(o) ?? -1;
      if (n !== -1 && n < at) next.set(o, (n = text.indexOf(o, at)));
      if (n !== -1 && n < where) [first, where] = [o, n]; // "```" is listed before "`", so it wins a tie
    }
    if (first === null) return out + text.slice(at);
    out += text.slice(at, where) + " ";
    if (first === "`") {
      const close = text.indexOf("`", where + 1);
      const line = text.indexOf("\n", where + 1);
      if (close === -1 || (line !== -1 && line < close)) {
        out += "`"; // a lone backtick is text
        at = where + 1;
        continue;
      }
      at = close + 1;
    } else {
      const end = first === "```" ? "```" : "-->";
      const close = text.indexOf(end, where + (first === "```" ? 3 : 2)); // "<!-->" closes itself
      if (close === -1) return out;
      at = close + end.length;
    }
  }
}

export function replyDirection(text: string): "ltr" | "rtl" | undefined {
  const prose = proseOf(text, true);
  const letter = /\p{L}/u.exec(prose)?.[0];
  if (!letter) return undefined;
  return RTL_LETTER.test(letter) ? "rtl" : "ltr";
}

function TaskBox({ done }: { done: boolean }) {
  const { t } = useTranslation();
  return (
    <span className={done ? "md-task is-done" : "md-task"} role="img" aria-label={t(done ? "markdown.task_done" : "markdown.task_open")}>
      <Icon name={done ? "task_done" : "task_open"} size={16} />
    </span>
  );
}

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

// 019 (D-47): code coloured by highlight.js, through lowlight, which gives a syntax tree that renders
// as React elements: no HTML is parsed. Only these languages ship, each also known by its aliases
// (sh, zsh, py, ts, js, rs, yml, html, toml…); a block names its language or stays plain, never
// guessed. A diff stays ours (its line marks, in Code); so does anything too long to colour quickly.
const lowlight = createLowlight({ bash, css, go, ini, javascript, json, markdown, python, rust, sql, typescript, xml, yaml });
const HIGHLIGHT_MAX = 100_000;

const highlightCode = () => (tree: Hast) => {
  const walk = (node: Hast) => {
    if (node.tagName !== "pre") return node.children?.forEach(walk);
    const code = node.children?.find((c) => c.tagName === "code");
    const lang = languageOf(node);
    const text = textOf(code);
    if (!code || !lang || !lowlight.registered(lang) || text.length > HIGHLIGHT_MAX) return;
    code.children = lowlight.highlight(lang, text).children as Hast[];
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
      rehypePlugins: [footnoteLabel(`${prefix}footnote-label`), highlightCode],
    };
  }, [t, i18n.language, prefix]);
  // 019: the reply as a whole takes the direction of its own words (an English reply in an Arabic
  // board reads left to right throughout, each block lined up), and each block still its own.
  return (
    <div className="markdown" dir={replyDirection(text)}>
      <ReactMarkdown remarkPlugins={[remarkGfm, dropComments]} {...options} urlTransform={urlTransform} components={COMPONENTS}>
        {text}
      </ReactMarkdown>
    </div>
  );
}
