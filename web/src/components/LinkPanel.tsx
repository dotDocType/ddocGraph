import { useState } from "react";
import { type ApiError, get, type LinkData, type MapData } from "../api";
import { useTexts } from "../language";
import { errorText, linkTiers } from "../model";
import type { Texts } from "../texts/en";
import { useAnswer, type Params } from "../useAnswer";
import { breakable, FileName, UsesIcon } from "./Name";

interface Props {
  map: MapData;
  view: Params;
  source: number;
  target: number;
  off: string[];
  onOpenFiles(): void;
  onSelectGroup(index: number): void;
}

type Edge = LinkData["edges"][number];

/** The edges by the file that uses, then by the file that is used, in the order they came. */
function byFile(edges: Edge[]): [string, [string, Edge[]][]][] {
  const files = new Map<string, Map<string, Edge[]>>();
  for (const edge of edges) {
    const targets = files.get(edge.source) ?? new Map<string, Edge[]>();
    files.set(edge.source, targets.set(edge.target, [...(targets.get(edge.target) ?? []), edge]));
  }
  return [...files].map(([source, targets]) => [source, [...targets]]);
}

/** "line 11, references and injection" */
function reasons(edges: Edge[], t: Texts): string {
  const lines = [...new Set(edges.flatMap((edge) => edge.line ?? []))].sort((a, b) => a - b);
  const families = [...new Set(edges.map((edge) => t.family[edge.family].toLowerCase()))];
  return `${lines.length === 0 ? t.noLine : t.lines(lines)}, ${t.and(families)}`;
}

/** The files and lines behind one link. */
export function LinkPanel({ map, view, source, target, off, onOpenFiles, onSelectGroup }: Props) {
  const t = useTexts();
  const params = { ...view, source: map.groups[source]!.id, target: map.groups[target]!.id, off };
  const first = useAnswer<LinkData>("/api/link", { ...params, offset: "0" });
  const [more, setMore] = useState<LinkData[]>([]);
  const [failure, setFailure] = useState<ApiError>();
  const next = more.length > 0 ? more.at(-1)!.next_offset : first.data?.next_offset;
  const edges = [...(first.data?.edges ?? []), ...more.flatMap((page) => page.edges)];

  async function showMore() {
    try {
      const page = await get<LinkData>("/api/link", { ...params, offset: String(next) });
      setMore((pages) => [...pages, page]);
      setFailure(undefined);
    } catch (error) {
      setFailure(error as ApiError);
    }
  }

  const tiers = linkTiers(map, source, target, off);
  const count = tiers.reduce((sum, [, n]) => sum + n, 0);
  const evidence =
    tiers.length === 1
      ? `, ${t.allOf(...tiers[0]!)}`
      : tiers.length > 1
        ? `: ${tiers.map(([tier, n]) => t.someOf(tier, n)).join(", ")}`
        : `. ${t.linkHidden}`;
  const problem = first.error ?? failure;
  const name = (index: number) => (
    <button type="button" className="name-button" onClick={() => onSelectGroup(index)}>
      {breakable(map.groups[index]!.label)}
    </button>
  );

  return (
    <>
      <div>
        <h2 className="names">
          {name(source)} <span>{t.uses}</span> {name(target)}
        </h2>
        <p className="muted facts">
          {source > target && <span className="against">{t.againstTheOrder}</span>}
          <span>
            {t.edgesBetweenFiles(count)}
            {evidence}
          </span>
        </p>
        <p className="note">{tiers.map(([tier]) => t.tierMeaning[tier]).join(" ")}</p>
      </div>
      {map.grain !== "file" && (
        <button type="button" className="action" onClick={onOpenFiles}>
          {t.seeFiles}
        </button>
      )}
      <section>
        <h3>{t.filesAndLines}</h3>
        {problem && <p role="alert">{errorText(problem, t)}</p>}
        {!first.data && !first.error && <p className="note">{t.readingEvidence}</p>}
        <ul className="rows">
          {byFile(edges).map(([file, targets]) => (
            <li key={file}>
              <h4>
                <FileName>{file}</FileName>
              </h4>
              <ul>
                {targets.map(([path, found]) => (
                  <li key={path} className="edge-target">
                    <UsesIcon />
                    <span>
                      <FileName>{path}</FileName> <span className="muted">{reasons(found, t)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
        {next != null && (
          <button type="button" className="button" onClick={showMore}>
            {t.showMore}
          </button>
        )}
      </section>
    </>
  );
}
