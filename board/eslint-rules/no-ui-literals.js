// Constitution XI: every user-visible board string comes from the shared catalogue.
// Flags JSX text and literal text that would be rendered or shown as a visible attribute,
// including literals hidden in template strings, ternaries and logical expressions.
// LTR data (paths, names, commands) is passed in as props, never written as literals.

const VISIBLE_ATTRS = new Set([
  "title",
  "aria-label",
  "aria-description",
  "aria-placeholder",
  "aria-roledescription",
  "aria-valuetext",
  "placeholder",
  "alt",
  "label",
]);
const BUTTON_INPUT_TYPES = new Set(["submit", "button", "reset"]);

function isVisibleText(value) {
  // Punctuation-only or whitespace-only text (e.g. "·", ":") carries no language.
  return typeof value === "string" && /\p{L}/u.test(value);
}

// Returns the first expression node that would render language text, or null.
function findLiteralText(expr) {
  if (!expr) return null;
  switch (expr.type) {
    case "Literal":
      return isVisibleText(expr.value) ? expr : null;
    case "TemplateLiteral":
      if (expr.quasis.some((q) => isVisibleText(q.value.cooked ?? q.value.raw))) return expr;
      for (const e of expr.expressions) {
        if (findLiteralText(e)) return expr;
      }
      return null;
    case "ConditionalExpression":
      return findLiteralText(expr.consequent) || findLiteralText(expr.alternate);
    case "LogicalExpression":
      return findLiteralText(expr.left) || findLiteralText(expr.right);
    case "TSAsExpression":
    case "TSSatisfiesExpression":
    case "TSNonNullExpression":
      return findLiteralText(expr.expression);
    case "ArrayExpression":
      for (const el of expr.elements) {
        const hit = findLiteralText(el);
        if (hit) return hit;
      }
      return null;
    default:
      return null;
  }
}

function attrValueHasText(value) {
  if (!value) return null;
  if (value.type === "Literal") return isVisibleText(value.value) ? value : null;
  if (value.type === "JSXExpressionContainer") return findLiteralText(value.expression);
  return null;
}

function inputType(openingElement) {
  const attr = openingElement.attributes.find(
    (a) => a.type === "JSXAttribute" && a.name && a.name.name === "type",
  );
  if (!attr || !attr.value) return null;
  if (attr.value.type === "Literal") return String(attr.value.value);
  const e = attr.value.type === "JSXExpressionContainer" ? attr.value.expression : null;
  if (e && e.type === "Literal") return String(e.value);
  // A computed type might be a button: treat its value as visible (fail closed).
  return "submit";
}

export default {
  meta: {
    type: "problem",
    docs: { description: "Disallow user-visible string literals in JSX (use the i18n catalogue)" },
    schema: [],
    messages: {
      text: "User-visible JSX text must come from the i18n catalogue (t(...)).",
      attr: "Attribute '{{name}}' is user-visible and must come from the i18n catalogue.",
    },
  },
  create(context) {
    return {
      JSXText(node) {
        if (isVisibleText(node.value)) context.report({ node, messageId: "text" });
      },
      JSXAttribute(node) {
        const name = node.name && node.name.name;
        if (typeof name !== "string") return;
        let visible = VISIBLE_ATTRS.has(name);
        if (name === "value" && node.parent && node.parent.name && node.parent.name.name === "input") {
          visible = BUTTON_INPUT_TYPES.has(inputType(node.parent) ?? "");
        }
        if (!visible) return;
        const hit = attrValueHasText(node.value);
        if (hit) context.report({ node, messageId: "attr", data: { name } });
      },
      JSXExpressionContainer(node) {
        // Children only; attribute values are handled above.
        if (node.parent && node.parent.type === "JSXAttribute") return;
        const hit = findLiteralText(node.expression);
        if (hit) context.report({ node: hit, messageId: "text" });
      },
    };
  },
};
