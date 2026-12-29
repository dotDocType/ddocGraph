import type { ApiError, Freshness, Grain, MapAnswer, MapData, MapLink, Tier } from "./api";
import type { Texts } from "./texts/en";

export interface VisibleLink {
  source: number;
  target: number;
  against: boolean;
  count: number;
}

function visibleCount(link: MapLink, off: string[]): number {
  return link.edges.reduce(
    (sum, edge) => (off.includes(edge.family) || off.includes(edge.tier) ? sum : sum + edge.count),
    0,
  );
}

/** The links that still have an edge when the families and tiers in `off` are left out. */
export function visibleLinks(map: MapData, off: string[]): VisibleLink[] {
  return map.links
    .map((link) => ({
      source: link.source,
      target: link.target,
      against: link.against,
      count: visibleCount(link, off),
    }))
    .filter((link) => link.count > 0);
}

export function hiddenEdges(map: MapData, off: string[]): number {
  return map.links.reduce((sum, link) => sum + visibleCount(link, []) - visibleCount(link, off), 0);
}

/** Edges per family and per tier, whatever is filtered. */
export function totals(map: MapData): Record<string, number> {
  const sums: Record<string, number> = {};
  for (const link of map.links) {
    for (const { family, tier, count } of link.edges) {
      sums[family] = (sums[family] ?? 0) + count;
      sums[tier] = (sums[tier] ?? 0) + count;
    }
  }
  return sums;
}

/** The finding of the repository, for the heading. */
export function headline(map: MapData, links: VisibleLink[], t: Texts): { lead: string; rest: string } {
  const against = links.filter((link) => link.against).length;
  if (map.links.length === 0) return t.noLinks(map.grain);
  if (links.length === 0) return t.allHidden(map.links.length);
  if (map.cycles.length === 0) return t.noCycles(links.length);
  return t.linksAgainst(against, links.length);
}

/** The name of a group, from its id. */
export function groupLabel(id: string, grain: Grain, t: Texts): string {
  if (id.startsWith("db:")) return grain === "file" ? id.slice(3) : t.allTables;
  if (grain === "module") return id || t.noModule;
  if (grain === "file") return id;
  if (id === "*") return t.rootFiles;
  if (id === "**") return t.otherFiles;
  if (id.endsWith("/**")) return `${id.slice(0, -3)} ${t.otherFiles}`;
  return id.endsWith("/*") ? `${id.slice(0, -2)} ${t.filesHere}` : id;
}

export function withLabels(map: MapAnswer, t: Texts): MapData {
  return { ...map, groups: map.groups.map((group) => ({ ...group, label: groupLabel(group.id, map.grain, t) })) };
}

/** A failure as a sentence. */
export function errorText({ code, message, values }: ApiError, t: Texts): string {
  switch (code) {
    case "no_graph":
      return t.noGraph(values.project!);
    case "too_many_files":
      return t.tooManyFiles(values.files!, values.limit!);
    case "not_found":
      return t.notFound(message);
    case "bad_request":
      return t.badRequest(message);
    case "unreadable":
      return t.unreadable(message);
    case "offline":
      return t.offline;
    case "failed":
      return t.failed(values.status!);
  }
}

/** Why the graph is older than the code. */
export function staleText({ config_changed, added, removed, changed }: Freshness, t: Texts): string {
  const parts = [
    config_changed && t.configChanged,
    added > 0 && t.filesAdded(added),
    removed > 0 && t.filesRemoved(removed),
    changed > 0 && t.filesChanged(changed),
  ].filter(Boolean);
  return parts.join("; ") || t.needsBuild;
}

/** One link in words, for screen readers. */
export function linkSentence(map: MapData, link: VisibleLink, t: Texts): string {
  return t.linkSentence(map.groups[link.source]!.label, map.groups[link.target]!.label, link.count, link.against);
}

/** The heaviest links into and out of a group, at most `limit` each, and how many are left out. */
export function neighbours(
  links: VisibleLink[],
  index: number,
  limit: number,
): { usedBy: VisibleLink[]; uses: VisibleLink[]; more: number } {
  const heaviest = (a: VisibleLink, b: VisibleLink) => b.count - a.count;
  const usedBy = links.filter((link) => link.target === index).sort(heaviest);
  const uses = links.filter((link) => link.source === index).sort(heaviest);
  const more = Math.max(usedBy.length - limit, 0) + Math.max(uses.length - limit, 0);
  return { usedBy: usedBy.slice(0, limit), uses: uses.slice(0, limit), more };
}

/** How many links against the order each group takes part in, on either end; a group with none is not there. */
export function againstCounts(links: VisibleLink[]): Map<number, number> {
  const counts = new Map<number, number>();
  for (const { source, target, against } of links) {
    if (against) for (const end of [source, target]) counts.set(end, (counts.get(end) ?? 0) + 1);
  }
  return counts;
}

/** The group with most links against the order, on either end. */
export function mostAgainst(links: VisibleLink[]): { index: number; links: number } | undefined {
  const [first] = [...againstCounts(links)].sort((a, b) => b[1] - a[1] || a[0] - b[0]);
  return first && { index: first[0], links: first[1] };
}

/** Visible edges of one link per tier, the surest first. */
export function linkTiers(map: MapData, source: number, target: number, off: string[]): [Tier, number][] {
  const link = map.links.find((l) => l.source === source && l.target === target);
  const tiers: Tier[] = ["EXTRACTED", "INFERRED", "AMBIGUOUS"];
  return tiers
    .map((tier): [Tier, number] => [
      tier,
      link ? visibleCount({ ...link, edges: link.edges.filter((edge) => edge.tier === tier) }, off) : 0,
    ])
    .filter(([, count]) => count > 0);
}

export interface Section {
  title: string; // "" for one group that stands alone, with its full name
  rows: { index: number; name: string }[];
}

/** The groups by name, under what their names start with: the module or the folder above. */
export function sectionsByName(map: MapData): Section[] {
  const separator = map.grain === "module" ? "." : "/";
  const compare = (a: string, b: string) => a.localeCompare(b, "en");
  const above = new Map<string, number[]>();
  map.groups.forEach(({ id, kind }, index) => {
    const parent = kind === "code" ? id.slice(0, Math.max(id.lastIndexOf(separator), 0)) : "";
    above.set(parent, [...(above.get(parent) ?? []), index]);
  });
  return [...above]
    .flatMap(([title, indexes]): Section[] =>
      title === "" || (indexes.length === 1 && map.grain !== "file")
        ? indexes.map((index) => ({ title: "", rows: [{ index, name: map.groups[index]!.label }] }))
        : [
            {
              title,
              rows: indexes
                .map((index) => ({ index, name: map.groups[index]!.label.slice(title.length + 1) }))
                .sort((a, b) => compare(a.name, b.name)),
            },
          ],
    )
    .sort((a, b) => compare(a.title || a.rows[0]!.name, b.title || b.rows[0]!.name));
}

/** The groups by layer, in the order of the matrix. */
export function sectionsByLayer(map: MapData, t: Texts): Section[] {
  const layers = new Map<number, Section>();
  map.groups.forEach(({ layer, label }, index) => {
    const section = layers.get(layer) ?? { title: t.layer(layer), rows: [] };
    section.rows.push({ index, name: label });
    layers.set(layer, section);
  });
  return [...layers.values()];
}
