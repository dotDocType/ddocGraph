import { useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { MapData } from "../api";
import { useTexts } from "../language";
import type { VisibleLink } from "../model";
import { Name } from "./Name";

type Column = "source" | "target" | "count" | "order";
interface Sort {
  column: Column;
  descending: boolean;
}

const COLUMNS: Column[] = ["source", "target", "count", "order"];

interface Props {
  map: MapData;
  links: VisibleLink[];
  selected: [string, string] | undefined;
  onSelect(source: number, target: number): void;
}

/** Every link as text: the same data as the matrix, for the keyboard and for screen readers. */
export function LinkTable({ map, links, selected, onSelect }: Props) {
  const t = useTexts();
  const [sort, setSort] = useState<Sort>({ column: "order", descending: true });
  const [focused, setFocused] = useState<string>();
  const body = useRef<HTMLTableSectionElement>(null);

  const sorted = useMemo(() => {
    const label = (index: number) => map.groups[index]!.label;
    const compare: Record<Column, (a: VisibleLink, b: VisibleLink) => number> = {
      source: (a, b) => label(a.source).localeCompare(label(b.source), "en"),
      target: (a, b) => label(a.target).localeCompare(label(b.target), "en"),
      count: (a, b) => a.count - b.count,
      order: (a, b) => Number(a.against) - Number(b.against),
    };
    const sign = sort.descending ? -1 : 1;
    return [...links].sort(
      (a, b) => sign * compare[sort.column](a, b) || b.count - a.count || a.source - b.source || a.target - b.target,
    );
  }, [map, links, sort]);

  const key = (link: VisibleLink) => `${link.source}-${link.target}`;
  const isSelected = (link: VisibleLink) =>
    map.groups[link.source]!.id === selected?.[0] && map.groups[link.target]!.id === selected?.[1];
  const stop = sorted.find((link) => key(link) === focused) ?? sorted.find(isSelected) ?? sorted[0];

  function sortBy(column: Column) {
    const first = column === "count" || column === "order"; // the largest and the odd ones come first
    setSort({ column, descending: sort.column === column ? !sort.descending : first });
  }

  function onKeyDown(event: KeyboardEvent, index: number) {
    const last = sorted.length - 1;
    const next = {
      ArrowDown: Math.min(index + 1, last),
      ArrowUp: Math.max(index - 1, 0),
      Home: 0,
      End: last,
    }[event.key];
    if (next !== undefined) {
      event.preventDefault();
      (body.current!.rows[next] as HTMLElement).focus();
    } else if (event.key === "Enter") {
      event.preventDefault(); // or the same key press reaches the panel that opens
      onSelect(sorted[index]!.source, sorted[index]!.target);
    }
  }

  return (
    <div className="table-scroll">
      <table role="grid" aria-label={t.linksBetweenGroups}>
        <thead role="rowgroup">
          <tr role="row">
            {COLUMNS.map((column) => (
              <th
                key={column}
                scope="col"
                role="columnheader"
                className={`col-${column}`}
                aria-sort={sort.column !== column ? "none" : sort.descending ? "descending" : "ascending"}
              >
                <button type="button" onClick={() => sortBy(column)}>
                  {t.columns[column]}
                  <svg className="sort" viewBox="0 0 8 8" width="8" height="8" aria-hidden="true">
                    <path d="M4 1.5 7.5 6.5h-7z" />
                  </svg>
                </button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody ref={body} role="rowgroup">
          {sorted.map((link, index) => (
            <tr
              key={key(link)}
              role="row"
              tabIndex={link === stop ? 0 : -1}
              aria-selected={isSelected(link)}
              onClick={() => onSelect(link.source, link.target)}
              onFocus={() => setFocused(key(link))}
              onKeyDown={(event) => onKeyDown(event, index)}
            >
              <td role="gridcell" className="col-source">
                <Name>{map.groups[link.source]!.label}</Name>
              </td>
              <td role="gridcell" className="col-target">
                <Name>{map.groups[link.target]!.label}</Name>
              </td>
              <td role="gridcell" className="col-count">{t.count(link.count)}</td>
              <td role="gridcell" className="col-order">
                {link.against ? <span className="against">{t.against}</span> : <span className="follows">{t.follows}</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
