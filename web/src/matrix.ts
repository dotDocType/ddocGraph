import type { MapData } from "./api";
import type { VisibleLink } from "./model";

const SMALLEST = 4;
const LARGEST = 96;
const STEPS = [8, 12, 18];
const REACH = 8; // px around the pointer in which a mark is found
const EASY = 12; // px; a cell of this size is hit without help

export type Arrow = "ArrowUp" | "ArrowDown" | "ArrowLeft" | "ArrowRight";
export type Cell = [row: number, column: number];

/** The cell under a point of a matrix with `n` cells of `cell` px per side. */
export function cellAt(x: number, y: number, cell: number, n: number): Cell | null {
  const row = Math.floor(y / cell);
  const column = Math.floor(x / cell);
  return row >= 0 && column >= 0 && row < n && column < n ? [row, column] : null;
}

/** The mark under a point, or the closest one around it when the cells are small. */
export function markNear(links: VisibleLink[], x: number, y: number, cell: number): Cell | undefined {
  let best: Cell | undefined;
  let least = cell < EASY ? REACH : 0;
  for (const { source, target } of links) {
    const across = Math.max(target * cell - x, x - (target + 1) * cell, 0);
    const down = Math.max(source * cell - y, y - (source + 1) * cell, 0);
    const distance = Math.hypot(across, down);
    if (distance < least || (distance === 0 && least === 0 && !best)) {
      best = [source, target];
      least = distance;
    }
  }
  return best;
}

/** The nearest mark in the direction of the key: Left and Right in the row, Up and Down in the column. */
export function nextMark(links: VisibleLink[], from: Cell, key: Arrow): Cell {
  const [row, column] = from;
  const alongRow = key === "ArrowLeft" || key === "ArrowRight";
  const step = key === "ArrowRight" || key === "ArrowDown" ? 1 : -1;
  const at = alongRow ? column : row;
  let best: number | undefined;
  for (const { source, target } of links) {
    if ((alongRow ? source : target) !== (alongRow ? row : column)) continue;
    const place = alongRow ? target : source;
    if ((place - at) * step > 0 && (best === undefined || (best - place) * step > 0)) best = place;
  }
  if (best === undefined) return from;
  return alongRow ? [row, best] : [best, column];
}

export interface Band {
  layer: number;
  start: number;
  size: number;
}

/** The runs of groups in the same layer; the order keeps the groups of a layer together. */
export function layerBands(map: MapData): Band[] {
  const bands: Band[] = [];
  map.groups.forEach(({ layer }, start) => {
    const last = bands.at(-1);
    if (last?.layer === layer) last.size += 1;
    else bands.push({ layer, start, size: 1 });
  });
  return bands;
}

/** Pixels per cell for a matrix that fills the smaller side. */
export function fitCell(width: number, height: number, n: number): number {
  return Math.min(LARGEST, Math.max(SMALLEST, Math.min(width, height) / n));
}

/** The zoom steps: the fit, then the fixed sizes above it. */
export function cellSizes(fit: number): number[] {
  return [fit, ...STEPS.filter((size) => size > fit)];
}

/**
 * Where the label of a cycle goes. Below the box and on its left there are no marks, because every link
 * against the order is inside a cycle. `right` is where the window ends when it shows less than the matrix.
 * All values in px; null when the label fits in neither place.
 */
export function cycleLabel(
  start: number,
  end: number,
  side: number,
  width: number,
  right = side,
): { x: number; y: number; anchor: "start" | "end" } | null {
  if (end + 20 < side) {
    const limit = start < right ? right : side;
    if (start + width <= limit) return { x: start, y: end + 16, anchor: "start" };
    const x = Math.min(end, limit);
    if (x >= width) return { x, y: end + 16, anchor: "end" };
  }
  return start - 8 >= width ? { x: start - 8, y: end - 6, anchor: "end" } : null;
}
