import type { Family, Grain, MapData, Tier } from "./api";

type Edges = [family: Family, tier: Tier, count: number][];

/** A map from its groups, in order, and its links as [source, target, edges]. */
export function makeMap(ids: string[], links: [number, number, Edges][], more: Partial<MapData> = {}): MapData {
  return {
    build_id: "b1",
    grain: "module" as Grain,
    grains: ["module", "folder"],
    single_module: false,
    groups: ids.map((id, i) => ({
      id,
      label: id,
      kind: "code",
      files: 1,
      layer: ids.length - 1 - i,
      cycle: null,
    })),
    links: links.map(([source, target, edges]) => ({
      source,
      target,
      against: source > target,
      edges: edges.map(([family, tier, count]) => ({ family, tier, count })),
    })),
    cycles: [],
    layers: ids.length,
    hidden: {},
    ...more,
  };
}
