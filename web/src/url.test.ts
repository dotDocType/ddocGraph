import { expect, it } from "vitest";
import { readState, writeState, type ScreenState } from "./url";

const EMPTY: ScreenState = { scope: [], tests: false, off: [] };

it("round-trips odd characters", () => {
  const state: ScreenState = {
    grain: "folder",
    scope: [],
    tests: true,
    off: ["messages", "INFERRED"],
    link: ["Módulo A/x & y #1", "b~c"],
  };
  expect(readState(writeState(state))).toEqual(state);
});

it("round-trips a selection of files and a selected group", () => {
  const state: ScreenState = {
    grain: "file",
    within: "module",
    scope: ["Orders+Web", "Módulo A & B #1~x"],
    tests: false,
    off: [],
    group: "a%20b.cs",
  };
  expect(readState(writeState(state))).toEqual(state);
});

it("ignores unknown values", () => expect(readState("?grain=galaxy&off=nope")).toEqual(EMPTY));

it.each(["?grain=file", "?grain=file&within=module", "?grain=file&within=file&scope=a", "?grain=file&within=module&scope=a&scope=b&scope=c"])(
  "drops a file grain the server would refuse: %s",
  (search) => expect(readState(search)).toEqual(EMPTY),
);

it("keeps no scope without the file grain", () =>
  expect(readState("?grain=module&within=module&scope=a")).toEqual({ ...EMPTY, grain: "module" }));

it("needs both ends of a link", () => expect(readState("?link=a")).toEqual(EMPTY));

it("writes nothing for the first screen", () => expect(writeState(EMPTY)).toBe(""));
