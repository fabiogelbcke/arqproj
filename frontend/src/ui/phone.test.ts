import { beforeAll, describe, expect, it } from "vitest";

import cases from "./phone.cases.json";
import { formatPhone, loadPhoneFormatting, parsePhone, typingPhone } from "./phone";

// The same cases as the server's rule (backend/tests/test_whatsapp.py).
describe("parsePhone", () => {
  it.each(cases.valid)("reads %s as %s", (typed, stored) => expect(parsePhone(typed)).toBe(stored));
  it.each(cases.invalid)("refuses %j", (typed) => expect(parsePhone(typed)).toBeNull());
});

describe("formatPhone", () => {
  it("shows a Brazilian mobile as people write it, another country with its +", () => {
    expect(formatPhone("5511987654321")).toBe("(11) 98765-4321");
    expect(formatPhone("351912345678")).toBe("+351912345678");
  });
});

describe("typingPhone", () => {
  beforeAll(() => loadPhoneFormatting());
  // The shapes come from libphonenumber; these pin what clients see.
  it.each([
    ["11", "(11)"],
    ["119", "(11) 9"],
    ["119876543", "(11) 98765-43"],
    ["11987654321", "(11) 98765-4321"],
    ["11 98765 4321", "(11) 98765-4321"], // pasted or autofilled
    ["+16506445790", "+1 650 644 5790"], // another country, with its +
    ["+351912345678", "+351 912 345 678"],
  ])("shapes %s as %s", (typed, shown) => expect(typingPhone(typed)).toBe(shown));

  it("deleting leaves the text as it is, so a backspace over the dash stays done", () => {
    expect(typingPhone("(11) 98765", "(11) 98765-")).toBe("(11) 98765");
  });

  it("whatever it shows, the server reads the same number", () => {
    for (const typed of ["11987654321", "+5511987654321", "+16506445790"])
      expect(parsePhone(typingPhone(typed))).toBe(parsePhone(typed));
  });
});
