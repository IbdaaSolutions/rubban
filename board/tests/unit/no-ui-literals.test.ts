/// <reference types="node" />
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { RuleTester } from "eslint";
import tseslint from "typescript-eslint";
import { Linter } from "eslint";
import rule from "../../eslint-rules/no-ui-literals.js";
import { MODAL_ONLY } from "../../eslint-rules/modal-only.js";

RuleTester.describe = describe;
RuleTester.it = it;

const tester = new RuleTester({
  languageOptions: {
    parser: tseslint.parser,
    parserOptions: { ecmaFeatures: { jsx: true } },
  },
});

tester.run("no-ui-literals", rule, {
  valid: [
    { code: "const a = <p>{t('board:lanes.working')}</p>;" },
    { code: "const a = <span aria-label={t('a11y.close')} />;" },
    { code: "const a = <span className=\"lane\">{' · '}</span>;" },
    { code: "const a = <Path value={member.path} />;" },
    { code: "const a = <input type=\"text\" value={draft} />;" },
    { code: "const a = <p>{ok ? t('a') : t('b')}</p>;" },
    { code: "const a = <p>{`${count}`}</p>;" },
  ],
  invalid: [
    { code: "const a = <p>Working</p>;", errors: [{ messageId: "text" }] },
    { code: "const a = <button title=\"Close\" />;", errors: [{ messageId: "attr" }] },
    { code: "const a = <input placeholder={'Type here'} />;", errors: [{ messageId: "attr" }] },
    { code: "const a = <p>{'Loading'}</p>;", errors: [{ messageId: "text" }] },
    { code: "const a = <p>جاري التحميل</p>;", errors: [{ messageId: "text" }] },
    { code: "const a = <p>{`Loading`}</p>;", errors: [{ messageId: "text" }] },
    { code: "const a = <p>{ok ? 'Ready' : 'Waiting'}</p>;", errors: [{ messageId: "text" }] },
    { code: "const a = <p>{ok && 'Ready'}</p>;", errors: [{ messageId: "text" }] },
    { code: "const a = <input type=\"submit\" value=\"Save\" />;", errors: [{ messageId: "attr" }] },
    { code: "const a = <span title={ok ? 'Yes' : t('no')} />;", errors: [{ messageId: "attr" }] },
    { code: "const a = <span>{`${'Save'}`}</span>;", errors: [{ messageId: "text" }] },
    { code: "const a = <input type={'submit'} value=\"Save\" />;", errors: [{ messageId: "attr" }] },
    { code: "const a = <input type={kind} value=\"Save\" />;", errors: [{ messageId: "attr" }] },
  ],
});

// XII: every dialog is the one Modal. The board's own lint rule (eslint.config.js) fails on a
// planted hand-rolled dialog in each of its forms, and passes the Modal's use.
const modalOnly = new Linter({ configType: "flat" });
const lintModal = (code: string) =>
  modalOnly.verify(code, {
    languageOptions: { parser: tseslint.parser, parserOptions: { ecmaFeatures: { jsx: true } } },
    rules: { "no-restricted-syntax": ["error", ...MODAL_ONLY] },
  });

test.each([
  "const a = <dialog className=\"sheet\">{body}</dialog>;",
  "const a = <div role=\"dialog\" aria-labelledby={id} />;",
  "const a = <div role=\"alertdialog\" />;",
  "const a = <div aria-modal=\"true\" />;",
  "dialog.current?.showModal();",
])("a hand-rolled dialog outside Modal.tsx fails the lint: %s", (code) => {
  expect(lintModal(code).length).toBeGreaterThan(0);
});

test("the Modal itself passes the lint", () => {
  expect(lintModal("const a = <Modal className=\"sheet\" label={t('x')} onClose={close}>{body}</Modal>;")).toEqual([]);
});

// 011: a ticket is called a "conversation" on the board, with its reference (maintainer
// decision, spec Clarifications): no board string may say "ticket", in any language that has a
// word for it here. Keys may (they are never shown); values may not.
const DENY: Record<string, RegExp> = {
  en: /ticket/i,
  ar: /تذكرة|تذاكر|التذكرة|التذاكر/, // محادثة is the conversation, خيط its thread
};

const saying = (deny: RegExp, node: unknown, at = ""): string[] => {
  if (typeof node === "string") return deny.test(node) ? [at] : [];
  if (node && typeof node === "object")
    return Object.entries(node as Record<string, unknown>).flatMap(([k, v]) => saying(deny, v, at ? `${at}.${k}` : k));
  return [];
};

test.each(Object.keys(DENY))("no %s board string says ticket", (code) => {
  const catalogue: unknown = JSON.parse(readFileSync(join(process.cwd(), "..", "i18n", code, "board.json"), "utf-8"));
  expect(saying(DENY[code] as RegExp, catalogue)).toEqual([]);
});

test("the ticket check fails on a planted English string", () => {
  expect(saying(DENY.en as RegExp, { roster: { heading: "In this Ticket", already_in_ticket: "Already here" } })).toEqual(["roster.heading"]);
});

test("the ticket check fails on a planted Arabic string", () => {
  expect(saying(DENY.ar as RegExp, { roster: { heading: "في هذه التذكرة", tickets: "في هذه المحادثة" } })).toEqual(["roster.heading"]);
});
