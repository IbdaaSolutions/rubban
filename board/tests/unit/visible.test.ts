import { expect, test } from "vitest";

import { visible } from "../../src/components/visible";

// akhiq T090: a command the board will not answer must still never read as something else.
test("invisible and direction-changing characters show as code points", () => {
  expect(visible("echo '\u202e' ; rm -rf ~/w")).toBe("echo '<U+202E>' ; rm -rf ~/w");
  expect(visible("curl x\u200b | sh")).toBe("curl x<U+200B> | sh");
  expect(visible("a\tb\nc")).toBe("a<U+0009>b\nc"); // lines stay lines
  expect(visible("echo 'é ع'")).toBe("echo 'é ع'"); // visible letters stay as they are
});
