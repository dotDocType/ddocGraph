import { expect, it } from "vitest";
import { cellAt, cellSizes, cycleLabel, fitCell, layerBands, markNear, nextMark } from "./matrix";
import type { VisibleLink } from "./model";
import { makeMap } from "./testing";

const link = (source: number, target: number): VisibleLink => ({ source, target, against: source > target, count: 1 });

it("finds the cell under a point", () => {
  expect(cellAt(0, 0, 6, 145)).toEqual([0, 0]);
  expect(cellAt(13, 7, 6, 145)).toEqual([1, 2]);
  expect(cellAt(869.9, 869.9, 6, 145)).toEqual([144, 144]);
});

it.each([
  [-1, 5],
  [5, -1],
  [870, 5],
  [5, 870],
])("finds no cell outside the matrix at %d, %d", (x, y) => expect(cellAt(x, y, 6, 145)).toBeNull());

it("moves to the next mark of the row or the column, and stays when there is none", () => {
  const links = [link(1, 0), link(1, 4), link(1, 7), link(3, 4), link(6, 4)];
  expect(nextMark(links, [1, 4], "ArrowRight")).toEqual([1, 7]);
  expect(nextMark(links, [1, 4], "ArrowLeft")).toEqual([1, 0]);
  expect(nextMark(links, [1, 4], "ArrowDown")).toEqual([3, 4]);
  expect(nextMark(links, [6, 4], "ArrowUp")).toEqual([3, 4]);
  expect(nextMark(links, [1, 7], "ArrowRight")).toEqual([1, 7]);
  expect(nextMark(links, [1, 7], "ArrowDown")).toEqual([1, 7]);
});

it("covers every group with layer bands, without a gap", () => {
  const map = makeMap(["a", "b", "c", "d", "e"], []);
  [2, 1, 1, 0, 0].forEach((layer, i) => (map.groups[i]!.layer = layer));
  expect(layerBands(map)).toEqual([
    { layer: 2, start: 0, size: 1 },
    { layer: 1, start: 1, size: 2 },
    { layer: 0, start: 3, size: 2 },
  ]);
  expect(layerBands(makeMap([], []))).toEqual([]);
});

it("fits the smaller side, within limits", () => {
  expect(fitCell(1200, 870, 145)).toBe(6);
  expect(fitCell(1200, 1000, 145)).toBeCloseTo(6.897, 3);
  expect(fitCell(1200, 870, 3)).toBe(96);
  expect(fitCell(300, 300, 145)).toBe(4);
});

it("zooms from the fit to the larger steps", () => {
  expect(cellSizes(6)).toEqual([6, 8, 12, 18]);
  expect(cellSizes(8)).toEqual([8, 12, 18]);
  expect(cellSizes(96)).toEqual([96]);
});

it("puts the label of a cycle where a matrix has no marks: below it, or on its left", () => {
  expect(cycleLabel(100, 200, 500, 120)).toEqual({ x: 100, y: 216, anchor: "start" });
  expect(cycleLabel(400, 460, 500, 120)).toEqual({ x: 460, y: 476, anchor: "end" }); // would be cut on the right
  expect(cycleLabel(400, 500, 500, 120)).toEqual({ x: 392, y: 494, anchor: "end" }); // no room below
  expect(cycleLabel(40, 120, 120, 110)).toBeNull(); // no room at all
  expect(cycleLabel(300, 450, 900, 120, 380)).toEqual({ x: 380, y: 466, anchor: "end" }); // the window ends at 380
});

it("finds the mark near a point, because a small cell is hard to hit", () => {
  const links = [link(10, 10), link(10, 13), link(40, 2)];
  expect(markNear(links, 10 * 4 + 1, 10 * 4 + 1, 4)).toEqual([10, 10]);
  expect(markNear(links, 13 * 4 + 9, 10 * 4 + 6, 4)).toEqual([10, 13]); // 5 px to the right, 2 px below
  expect(markNear(links, 11.9 * 4, 10 * 4 + 2, 4)).toEqual([10, 10]); // the closer one of two
  expect(markNear(links, 25 * 4, 25 * 4, 4)).toBeUndefined();
  expect(markNear(links, 11 * 40 + 5, 10 * 40 + 5, 40)).toBeUndefined(); // a large cell needs no help
});
