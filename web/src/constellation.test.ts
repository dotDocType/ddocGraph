import { expect, it } from "vitest";
import { layout, linkNear, placeLabels, shortName, starNear } from "./constellation";
import { visibleLinks } from "./model";
import { makeMap } from "./testing";

const one: [["references", "EXTRACTED", number]] = [["references", "EXTRACTED", 1]];
const map = makeMap(
  ["Shop.Sales.Api", "Shop.Sales.Core", "Shop.Stock.Api", "Shop.Stock.Core", "Lonely"],
  [
    [0, 1, one],
    [2, 3, one],
  ],
);

it("places the same map at the same points every time, inside its bounds", () => {
  const { stars, width, height } = layout(map);
  expect(layout(map).stars).toEqual(stars);
  expect(stars).toHaveLength(5);
  for (const { x, y, r } of stars) {
    expect(Math.min(x - r, width - x - r, y - r, height - y - r)).toBeGreaterThan(-1e-6);
  }
});

it("keeps what is linked closer than what is not", () => {
  const { stars } = layout(map);
  const between = (a: number, b: number) => Math.hypot(stars[a]!.x - stars[b]!.x, stars[a]!.y - stars[b]!.y);
  expect(between(0, 1)).toBeLessThan(between(0, 3));
  expect(between(2, 3)).toBeLessThan(between(1, 2));
});

it("draws a group with more files larger", () => {
  const big = makeMap(["a", "b"], []);
  big.groups[1]!.files = 400;
  const { stars } = layout(big);
  expect(stars[1]!.r).toBeGreaterThan(stars[0]!.r * 2);
});

it("finds the star under the pointer, and the closest one when two are near", () => {
  const stars = [
    { x: 10, y: 10, r: 4 },
    { x: 24, y: 10, r: 4 },
  ];
  expect(starNear(stars, 12, 10)).toBe(0);
  expect(starNear(stars, 19, 10)).toBe(1);
  expect(starNear(stars, 60, 60)).toBeUndefined();
});

it("finds the link under the pointer", () => {
  const stars = [
    { x: 0, y: 0, r: 4 },
    { x: 100, y: 0, r: 4 },
    { x: 0, y: 100, r: 4 },
  ];
  const links = visibleLinks(makeMap(["a", "b", "c"], [[0, 1, one], [0, 2, one]]), []);
  expect(linkNear(links, stars, 50, 3)).toMatchObject({ source: 0, target: 1 });
  expect(linkNear(links, stars, 50, 50)).toBeUndefined();
  expect(linkNear(links, stars, 160, 0)).toBeUndefined(); // past the end of the line
});

it("never writes one name over another, and keeps every name inside", () => {
  const stars = [
    { x: 5, y: 50, r: 4 },
    { x: 8, y: 51, r: 4 },
    { x: 150, y: 50, r: 4 },
  ];
  const labels = placeLabels(stars, ["First.Name", "Other.Name", "Third"], [0, 1, 2], 200, 100);
  expect(labels.map((label) => label.index)).toEqual([0, 1, 2]); // the second goes above its star
  const [first, second] = labels;
  expect(Math.abs(first!.y - second!.y)).toBeGreaterThanOrEqual(14);
  expect(labels.every(({ x, text }) => x - text.length * 3.6 >= 0 && x + text.length * 3.6 <= 200)).toBe(true);
  expect(placeLabels(stars, ["a", "b", "c"], [], 200, 100)).toEqual([]);
});

it("shortens a name to the part that tells groups apart", () => {
  expect(shortName("Shop.Sales.Api", "module")).toBe("Sales.Api");
  expect(shortName("Host", "module")).toBe("Host");
  expect(shortName("src/pages/App", "folder")).toBe("App");
  expect(shortName("src/a/One.cs", "file")).toBe("One.cs");
});
