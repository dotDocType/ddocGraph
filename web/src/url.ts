import type { Family, Grain, Tier } from "./api";

export interface ScreenState {
  grain?: Grain;
  within?: "module" | "folder";
  scope: string[];
  tests: boolean;
  off: string[]; // families and tiers that are filtered out
  link?: [string, string];
  group?: string;
}

export const FAMILIES: Family[] = ["references", "inheritance", "injection", "messages", "routes", "tables"];
export const TIERS: Tier[] = ["EXTRACTED", "INFERRED", "AMBIGUOUS"];

/** The state in a query string; what is unknown or would be refused by the server is left out. */
export function readState(search: string): ScreenState {
  const params = new URLSearchParams(search);
  const known: string[] = [...FAMILIES, ...TIERS];
  const state: ScreenState = {
    scope: [],
    tests: params.get("tests") === "1",
    off: params.getAll("off").filter((key) => known.includes(key)),
  };
  const grain = params.get("grain");
  if (grain === "module" || grain === "folder") state.grain = grain;
  if (grain === "file") {
    const within = params.get("within");
    const scope = params.getAll("scope");
    if ((within === "module" || within === "folder") && (scope.length === 1 || scope.length === 2)) {
      Object.assign(state, { grain, within, scope });
    }
  }
  const [source, target] = params.getAll("link");
  if (source !== undefined && target !== undefined) state.link = [source, target];
  const group = params.get("group");
  if (group !== null) state.group = group;
  return state;
}

export function writeState(state: ScreenState): string {
  const params = new URLSearchParams();
  if (state.grain) params.set("grain", state.grain);
  if (state.within) params.set("within", state.within);
  for (const id of state.scope) params.append("scope", id);
  if (state.tests) params.set("tests", "1");
  for (const key of state.off) params.append("off", key);
  for (const id of state.link ?? []) params.append("link", id);
  if (state.group !== undefined) params.set("group", state.group);
  const query = params.toString();
  return query && `?${query}`;
}
