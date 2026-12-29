import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY } from "d3-force";
import type { Grain, MapData } from "./api";
import type { VisibleLink } from "./model";

const FAMILY = 12; // groups; a larger family is too general to stand together
const LETTER = 7.3; // px, a letter of a name
const LINE = 14; // px, the height of a name
const REACH = 6; // px around a star or a line in which it is found

export interface Star {
  x: number;
  y: number;
  r: number;
}

/** What the name of a group starts with: the module or the folder above it. */
function family({ grain, groups }: MapData, index: number): string {
  const { id, kind } = groups[index]!;
  return kind === "code" ? id.slice(0, Math.max(id.lastIndexOf(grain === "module" ? "." : "/"), 0)) : "";
}

/**
 * A place for every group: linked groups pull each other, all push each other away, and groups whose names
 * start the same stay together. The filters do not count, so nothing moves when they change. The same map
 * always gives the same places.
 */
export function layout(map: MapData): { stars: Star[]; width: number; height: number } {
  const degree = map.groups.map(() => 0);
  for (const { source, target } of map.links) {
    degree[source]! += 1;
    degree[target]! += 1;
  }
  const members = new Map<string, number[]>();
  map.groups.forEach((_, i) => {
    const name = family(map, i);
    if (name) members.set(name, [...(members.get(name) ?? []), i]);
  });
  const families = [...members.values()].filter(({ length }) => length > 1 && length <= FAMILY);

  // Every file is one file, so there the number of links gives the size.
  const nodes: (Star & { vx?: number; vy?: number; degree: number })[] = map.groups.map(({ files }, i) => ({
    x: NaN, // the simulation starts from a spiral
    y: NaN,
    r: 3 + 0.8 * Math.sqrt(map.grain === "file" ? degree[i]! : files),
    degree: degree[i]!,
  }));
  const ticks = nodes.length > 300 ? 150 : 300;
  // Nothing else holds a group without links, so the middle pulls it more.
  const pull = (node: { degree: number }) => (node.degree === 0 ? 0.4 : 0.06);
  forceSimulation(nodes)
    .alphaDecay(1 - 0.001 ** (1 / ticks))
    .force("links", forceLink(map.links.map(({ source, target }) => ({ source, target }))).distance(40))
    .force("push", forceManyBody().strength(-120).distanceMax(300))
    .force("collide", forceCollide<(typeof nodes)[number]>((node) => node.r + 4))
    .force("x", forceX<(typeof nodes)[number]>().strength(pull))
    .force("y", forceY<(typeof nodes)[number]>().strength((node) => 1.3 * pull(node)))
    .force("families", (alpha) => {
      for (const indexes of families) {
        const x = indexes.reduce((sum, i) => sum + nodes[i]!.x, 0) / indexes.length;
        const y = indexes.reduce((sum, i) => sum + nodes[i]!.y, 0) / indexes.length;
        for (const i of indexes) {
          nodes[i]!.vx! += (x - nodes[i]!.x) * alpha * 0.5;
          nodes[i]!.vy! += (y - nodes[i]!.y) * alpha * 0.5;
        }
      }
    })
    .stop()
    .tick(ticks);

  const left = Math.min(...nodes.map(({ x, r }) => x - r));
  const top = Math.min(...nodes.map(({ y, r }) => y - r));
  const stars = nodes.map(({ x, y, r }) => ({ x: x - left, y: y - top, r }));
  return {
    stars,
    width: Math.max(...stars.map(({ x, r }) => x + r)),
    height: Math.max(...stars.map(({ y, r }) => y + r)),
  };
}

/** The star under a point, or the closest one around it. */
export function starNear(stars: Star[], x: number, y: number): number | undefined {
  let best: number | undefined;
  let least = REACH;
  stars.forEach((star, i) => {
    const distance = Math.hypot(star.x - x, star.y - y) - star.r;
    if (distance < least) {
      best = i;
      least = distance;
    }
  });
  return best;
}

/** The link whose line passes closest to a point. */
export function linkNear(links: VisibleLink[], stars: Star[], x: number, y: number): VisibleLink | undefined {
  let best: VisibleLink | undefined;
  let least = REACH;
  for (const link of links) {
    const a = stars[link.source]!;
    const b = stars[link.target]!;
    const [dx, dy] = [b.x - a.x, b.y - a.y];
    const along = Math.min(1, Math.max(0, ((x - a.x) * dx + (y - a.y) * dy) / (dx * dx + dy * dy || 1)));
    const distance = Math.hypot(a.x + along * dx - x, a.y + along * dy - y);
    if (distance < least) {
      best = link;
      least = distance;
    }
  }
  return best;
}

export interface Label {
  index: number;
  text: string;
  x: number; // the middle
  y: number; // the base line
}

/** The names that fit without touching each other, the first ones of `order` first: below a star, else above it. */
export function placeLabels(stars: Star[], names: string[], order: number[], width: number, height: number): Label[] {
  const taken: [left: number, right: number, y: number][] = [];
  const labels: Label[] = [];
  for (const index of order) {
    const star = stars[index]!;
    const text = names[index]!;
    const half = (text.length * LETTER) / 2 + 2;
    const x = Math.max(half, Math.min(width - half, star.x));
    const y = [star.y + star.r + LINE - 2, star.y - star.r - 4].find(
      (y) =>
        y >= LINE &&
        y <= height - 3 &&
        taken.every(([left, right, other]) => x + half < left || x - half > right || Math.abs(other - y) >= LINE),
    );
    if (y === undefined) continue;
    taken.push([x - half, x + half, y]);
    labels.push({ index, text, x, y });
  }
  return labels;
}

/** The last part of a path, or the last two of a module: "Domain" alone would not say whose. */
export function shortName(label: string, grain: Grain): string {
  return grain === "module" ? label.split(".").slice(-2).join(".") : label.slice(label.lastIndexOf("/") + 1);
}
