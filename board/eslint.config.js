import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";
import noUiLiterals from "./eslint-rules/no-ui-literals.js";
import { MODAL_FILE, MODAL_ONLY } from "./eslint-rules/modal-only.js";

export default tseslint.config(
  { ignores: ["dist", "node_modules", "playwright-report", "test-results"] },
  {
    files: ["**/*.{ts,tsx}"],
    extends: [js.configs.recommended, ...tseslint.configs.strict],
    languageOptions: { ecmaVersion: 2023, globals: globals.browser },
    plugins: {
      "react-hooks": reactHooks,
      rubban: { rules: { "no-ui-literals": noUiLiterals } },
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      "rubban/no-ui-literals": "error",
    },
  },
  {
    // One Modal for every dialog (XII): role="dialog", aria-modal, <dialog> and showModal only there.
    files: ["src/**/*.{ts,tsx}"],
    ignores: [MODAL_FILE],
    rules: { "no-restricted-syntax": ["error", ...MODAL_ONLY] },
  },
  {
    // Tests may use literals to describe behaviour; lint fixtures are linted on purpose by the gate test.
    files: ["tests/unit/**/*.{ts,tsx}", "tests/e2e/**/*.{ts,tsx}"],
    rules: { "rubban/no-ui-literals": "off" },
  },
  { ignores: ["tests/lint-fixtures/**"] },
);
