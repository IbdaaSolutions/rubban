// Constitution XII (keyboard operable): every modal dialog on the board is the one Modal
// primitive (src/components/Modal.tsx), so each moves focus in, traps it, closes on Escape,
// returns focus and is portalled the same way. A hand-rolled dialog anywhere else is an error.
// Used by eslint.config.js (no-restricted-syntax) and proved by tests/unit/no-ui-literals.test.ts.

const message = "Use the Modal primitive (src/components/Modal.tsx) for every dialog: no hand-rolled dialogs.";

export const MODAL_ONLY = [
  { selector: "JSXOpeningElement[name.name='dialog']", message },
  { selector: "JSXAttribute[name.name='role'][value.value=/^(alert)?dialog$/]", message },
  { selector: "JSXAttribute[name.name='aria-modal']", message },
  { selector: "CallExpression[callee.property.name='showModal']", message },
];

/** The file allowed to draw a dialog. */
export const MODAL_FILE = "src/components/Modal.tsx";
