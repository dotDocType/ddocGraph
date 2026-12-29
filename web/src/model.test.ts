import { expect, it } from "vitest";
import type { Grain } from "./api";
import { groupLabel, headline, hiddenEdges, mostAgainst, neighbours, sectionsByLayer, sectionsByName, totals, visibleLinks } from "./model";
import { makeMap } from "./testing";
import { en } from "./texts/en";

const map = makeMap(
  ["web", "app", "core"],
  [
    [0, 1, [["references", "EXTRACTED", 3], ["messages", "INFERRED", 1]]],
    [1, 2, [["messages", "INFERRED", 2]]],
  ],
);

it("drops a link when all its edges are filtered, and counts what is hidden", () => {
  expect(visibleLinks(map, ["messages"]).map((l) => l.count)).toEqual([3]);
  expect(hiddenEdges(map, ["messages"])).toBe(3);
});

it("filters by tier as well, and never counts an edge twice", () => {
  expect(visibleLinks(map, ["INFERRED"]).map((l) => l.count)).toEqual([3]);
  expect(hiddenEdges(map, ["messages", "INFERRED"])).toBe(3);
  expect(visibleLinks(map, []).map((l) => l.count)).toEqual([4, 2]);
});

it("counts every family and tier, filtered or not", () => {
  expect(totals(map)).toEqual({ references: 3, messages: 3, EXTRACTED: 3, INFERRED: 3 });
});

/** `links` links, the first `against` of them against the order. */
function finding(against: number, links: number, grain: Grain, cycles: number[] = []) {
  const pairs = Array.from({ length: links }, (_, i): [number, number, [["references", "EXTRACTED", 1]]] => [
    i < against ? 99 : 0,
    i < against ? i : i + 1,
    [["references", "EXTRACTED", 1]],
  ]);
  const ids = Array.from({ length: 100 }, (_, i) => `g${i}`);
  return makeMap(ids, pairs, { grain, cycles });
}

it.each([
  [finding(2, 9, "module", [3]), "2 of 9 links", "run against the computed order"],
  [finding(1, 9, "module", [2]), "1 of 9 links", "runs against the computed order"],
  [finding(0, 9, "module"), "No cycles.", "All 9 links follow the computed order"],
  [finding(0, 1, "module"), "No cycles.", "The only link follows the computed order"],
  [finding(0, 0, "folder"), "No dependencies", "between these folders"],
])("states the finding", (given, lead, rest) => {
  expect(headline(given, visibleLinks(given, []), en)).toEqual({ lead, rest });
});

it("does not say that a filtered cycle is gone", () => {
  const cyclic = makeMap(
    ["a", "b"],
    [
      [0, 1, [["references", "EXTRACTED", 5]]],
      [1, 0, [["messages", "INFERRED", 1]]],
    ],
    { cycles: [2] },
  );
  expect(headline(cyclic, visibleLinks(cyclic, ["messages"]), en)).toEqual({
    lead: "0 of 1 links",
    rest: "run against the computed order",
  });
});

it("tells filtered links from missing ones", () => {
  expect(headline(map, visibleLinks(map, ["EXTRACTED", "INFERRED"]), en)).toEqual({
    lead: "All 2 links",
    rest: "are hidden by the filters",
  });
});

it("lists the heaviest neighbours of a group and counts the rest", () => {
  const ids = Array.from({ length: 12 }, (_, i) => `g${i}`);
  const users: [number, number, [["references", "EXTRACTED", number]]][] = Array.from({ length: 8 }, (_, i) => [
    i,
    8,
    [["references", "EXTRACTED", i + 1]],
  ]);
  const star = makeMap(ids, [...users, [8, 9, [["references", "EXTRACTED", 2]]], [8, 0, [["references", "EXTRACTED", 7]]]]);
  const { usedBy, uses, more } = neighbours(visibleLinks(star, []), 8, 5);
  expect(usedBy.map((l) => l.source)).toEqual([7, 6, 5, 4, 3]);
  expect(uses.map((l) => l.target)).toEqual([0, 9]);
  expect(more).toBe(3);
});

it("names the group with most links against the order", () => {
  const pairs = [[2, 0], [3, 0], [3, 1], [0, 3]] as const;
  const cyclic = makeMap(
    ["a", "b", "c", "d"],
    pairs.map(([s, t]) => [s, t, [["references", "EXTRACTED", 1]]]),
    { cycles: [4] },
  );
  expect(mostAgainst(visibleLinks(cyclic, []))).toEqual({ index: 0, links: 2 });
  expect(mostAgainst(visibleLinks(map, []))).toBeUndefined();
});

it("names the groups that are not a module, a folder or a file", () => {
  const folders = ["src/a", "src/*", "src/**", "*", "**", "db:database"].map((id) => groupLabel(id, "folder", en));
  expect(folders).toEqual([
    "src/a",
    "src (files here)",
    "src (other files)",
    "(root files)",
    "(other files)",
    "Tables",
  ]);
  expect(["", "web", "db:database"].map((id) => groupLabel(id, "module", en))).toEqual(["(no module)", "web", "Tables"]);
  expect(["src/a.js", "db:dbo.orders"].map((id) => groupLabel(id, "file", en))).toEqual(["src/a.js", "dbo.orders"]);
});

const rows = (sections: ReturnType<typeof sectionsByName>) =>
  sections.map(({ title, rows }) => [title, rows.map((row) => row.name)]);

it("groups names by what they start with, and leaves a name alone in full", () => {
  const map = makeMap(["Shop.Sales.Web", "Shop.Core", "Tools.Cli.Run", "Host", "Shop.Sales.Api", "Shop.Sales"], []);
  expect(rows(sectionsByName(map))).toEqual([
    ["", ["Host"]],
    ["Shop", ["Core", "Sales"]],
    ["Shop.Sales", ["Api", "Web"]],
    ["", ["Tools.Cli.Run"]],
  ]);
  expect(sectionsByName(map)[1]!.rows[0]!.index).toBe(1);
});

it("groups folders by the folder above, with the files directly inside it", () => {
  const map = makeMap(["src/a", "src/b.c", "src/*", "*"], [], { grain: "folder" });
  map.groups.forEach((group) => (group.label = groupLabel(group.id, "folder", en)));
  expect(rows(sectionsByName(map))).toEqual([
    ["", ["(root files)"]],
    ["src", ["(files here)", "a", "b.c"]],
  ]);
});

it("groups by layer in the order of the matrix, with full names", () => {
  const map = makeMap(["Shop.Web", "Shop.Api", "Shop.Core"], []);
  map.groups.forEach((group, i) => (group.layer = i < 2 ? 1 : 0));
  expect(rows(sectionsByLayer(map, en))).toEqual([
    ["Layer 1", ["Shop.Web", "Shop.Api"]],
    ["Layer 0", ["Shop.Core"]],
  ]);
});

it("always puts a file under its folder, because its own name is what one looks for", () => {
  const map = makeMap(["src/a/One.cs", "src/b/Two.cs", "src/b/Three.cs"], [], { grain: "file" });
  expect(rows(sectionsByName(map))).toEqual([
    ["src/a", ["One.cs"]],
    ["src/b", ["Three.cs", "Two.cs"]],
  ]);
});
