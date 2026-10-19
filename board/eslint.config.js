import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";
import noUiLiterals from "./eslint-rules/no-ui-literals.js";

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
    // Tests may use literals to describe behaviour; lint fixtures are linted on purpose by the gate test.
    files: ["tests/unit/**/*.{ts,tsx}", "tests/e2e/**/*.{ts,tsx}"],
    rules: { "rubban/no-ui-literals": "off" },
  },
  { ignores: ["tests/lint-fixtures/**"] },
);
