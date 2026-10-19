import { RuleTester } from "eslint";
import tseslint from "typescript-eslint";
import rule from "../../eslint-rules/no-ui-literals.js";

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
