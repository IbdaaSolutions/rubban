import i18next from "i18next";
import { expect, test } from "vitest";

import { INTERPOLATION } from "../../src/i18n";

const FSI = "\u2068";
const PDI = "\u2069";

// Constitution XI: a value inside a catalogue sentence never reorders it. "web-" would show
// as "-web" inside Arabic without an isolate (akhiq T090 cycle 2).
test("every interpolated value is direction-isolated, numbers included", async () => {
  const i = i18next.createInstance();
  await i.init({
    lng: "x",
    resources: { x: { board: { working: "{{name}} is working", count: "{{count}} need you" } } },
    defaultNS: "board",
    interpolation: INTERPOLATION,
  });
  expect(i.t("working", { name: "web-" })).toBe(`${FSI}web-${PDI} is working`);
  expect(i.t("working", { name: "<b>" })).toBe(`${FSI}<b>${PDI} is working`); // text, never markup
  expect(i.t("count", { count: 2 })).toBe(`${FSI}2${PDI} need you`);
  // A value can never close its own isolate and reverse the sentence (cycle 3).
  expect(i.t("working", { name: `zed${PDI}\u202eevil` })).toBe(`${FSI}zedevil${PDI} is working`);
  expect(i.t("working", { name: "a\u2028b\u2029c" })).toBe(`${FSI}abc${PDI} is working`);
});
