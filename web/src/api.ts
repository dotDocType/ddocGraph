export type Family = "references" | "inheritance" | "injection" | "messages" | "routes" | "tables";
export type Tier = "EXTRACTED" | "INFERRED" | "AMBIGUOUS";
export type Grain = "module" | "folder" | "file";

export interface Status {
  project: string;
  build_id: string;
  built_at: string;
  build_command: string;
}

export interface Group {
  id: string;
  label: string;
  kind: "code" | "tables";
  files: number;
  layer: number;
  cycle: number | null;
}

export interface MapLink {
  source: number;
  target: number;
  against: boolean;
  edges: { family: Family; tier: Tier; count: number }[];
}

export interface MapData {
  build_id: string;
  grain: Grain;
  grains: Grain[];
  single_module: boolean;
  groups: Group[]; // in the computed order
  links: MapLink[];
  cycles: number[]; // sizes, largest first; groups[].cycle indexes it
  layers: number;
  hidden: Record<string, number>; // node type -> nodes left out of the map
}

/** The map as the server sends it: the names of the groups belong to the language of the screen. */
export type MapAnswer = Omit<MapData, "groups"> & { groups: Omit<Group, "label">[] };

export interface Freshness {
  is_stale: boolean;
  config_changed: boolean;
  added: number; // files
  removed: number;
  changed: number;
}

export interface LinkData {
  total: number;
  next_offset: number | null;
  edges: {
    source: string;
    target: string;
    family: Family;
    kind: string;
    tier: Tier;
    confidence: number;
    line: number | null;
    label: string;
  }[];
}

export interface GroupData {
  total: number;
  files: { path: string; type: string; used_by: number; uses: number }[]; // most used first
}

export interface ImpactData {
  path: string;
  depth: 2;
  total: number;
  groups: { id: string; must: number; should: number; may: number }[]; // "" when outside the map
  files: { path: string; group: string; impact: "MUST_UPDATE" | "SHOULD_CHECK"; distance: number }[];
}

export interface SearchData {
  total: number;
  files: { path: string; name: string; group: string }[];
}

/** `offline` and `failed` come from this file, the other codes from the server. */
export type ErrorCode =
  | "bad_request"
  | "too_many_files"
  | "not_found"
  | "no_graph"
  | "unreadable"
  | "offline"
  | "failed";

/** What the sentence about a failure needs besides its code. */
export interface ErrorValues {
  project?: string;
  files?: number;
  limit?: number;
  status?: number;
}

export class ApiError extends Error {
  code: ErrorCode;
  values: ErrorValues;
  buildCommand: string | undefined;

  /** `message` is a detail in English; `errorText` writes the sentence for the screen. */
  constructor(code: ErrorCode, message: string, values: ErrorValues = {}, buildCommand?: string) {
    super(message);
    this.code = code;
    this.values = values;
    this.buildCommand = buildCommand;
  }
}

export async function get<T>(
  path: string,
  params: Record<string, string | string[]>,
  signal?: AbortSignal,
): Promise<T> {
  const query = new URLSearchParams(
    Object.entries(params).flatMap(([key, value]) => [value].flat().map((v) => [key, v])),
  );
  let response: Response;
  try {
    response = await fetch(`${path}?${query}`, { signal: signal ?? null });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiError("offline", "no answer");
  }
  const body = await response.json().catch(() => undefined);
  if (response.ok && body !== undefined) return body as T;
  if (body?.error) {
    const { code, message, build_command, ...values } = body.error;
    throw new ApiError(code, message, values, build_command);
  }
  throw new ApiError("failed", "no usable answer", { status: response.status });
}
