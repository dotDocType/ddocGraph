import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { MapData } from "../api";
import { useTexts } from "../language";
import { againstCounts, sectionsByLayer, sectionsByName, type VisibleLink } from "../model";
import { Name } from "./Name";

interface Props {
  map: MapData;
  links: VisibleLink[];
  chosen: string[]; // the selected group, or both ends of the selected link
  onSelectGroup(index: number): void;
}

/** Every group of the map by name: the way in for who knows a name, or wants to see which ones exist. */
export function GroupList({ map, links, chosen, onSelectGroup }: Props) {
  const t = useTexts();
  const id = useId();
  const [text, setText] = useState("");
  const [byLayer, setByLayer] = useState(false);
  const [focused, setFocused] = useState<number>();
  const list = useRef<HTMLDivElement>(null);
  const against = useMemo(() => againstCounts(links), [links]);
  const all = useMemo(() => (byLayer ? sectionsByLayer(map, t) : sectionsByName(map)), [map, byLayer, t]);

  const query = text.trim().toLowerCase();
  const sections = all
    .map((section) => ({
      ...section,
      rows: section.rows.filter(({ index }) => map.groups[index]!.label.toLowerCase().includes(query)),
    }))
    .filter((section) => section.rows.length > 0);
  const rows = sections.flatMap((section) => section.rows.map((row) => row.index));
  const isChosen = (index: number) => chosen.includes(map.groups[index]!.id);
  const stop = rows.find((index) => index === focused) ?? rows.find(isChosen) ?? rows[0];

  // A selection made elsewhere is brought into view here.
  const first = chosen[0];
  useEffect(() => {
    if (first !== undefined) list.current!.querySelector("[aria-current]")?.scrollIntoView?.({ block: "nearest" });
  }, [first, byLayer]);

  function focusRow(at: number) {
    list.current!.querySelectorAll("button")[at]?.focus();
  }

  function onRowKey(event: KeyboardEvent, index: number) {
    const at = rows.indexOf(index);
    const last = rows.length - 1;
    const next = { ArrowDown: Math.min(at + 1, last), ArrowUp: Math.max(at - 1, 0), Home: 0, End: last }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    focusRow(next);
  }

  function onFilterKey(event: KeyboardEvent) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      focusRow(0);
    } else if (event.key === "Enter" && rows[0] !== undefined) {
      event.preventDefault(); // or the same key press reaches the panel that opens
      onSelectGroup(rows[0]);
    }
  }

  return (
    <section className="groups" aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>
        {t.grainTitle[map.grain]} <span className="count">{t.count(map.groups.length)}</span>
      </h2>
      <input
        type="search"
        className="field"
        aria-label={t.filterList(map.grain)}
        placeholder={t.filterList(map.grain)}
        autoComplete="off"
        spellCheck={false}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onFilterKey}
      />
      <div className="groups-order">
        <div className="switch" role="group" aria-label={t.sort}>
          <button type="button" aria-pressed={!byLayer} onClick={() => setByLayer(false)}>
            {t.byName}
          </button>
          <button type="button" aria-pressed={byLayer} onClick={() => setByLayer(true)}>
            {t.byLayer}
          </button>
        </div>
        {against.size > 0 && <span className="groups-against">{t.against}</span>}
      </div>
      <div className="groups-list" ref={list}>
        {sections.map(({ title, rows }) => (
          <div
            key={title || rows[0]!.index}
            role={title ? "group" : undefined}
            aria-label={title || undefined}
            className={title ? "has-title" : undefined}
          >
            {title && <h3 className={byLayer ? "is-layer" : undefined}>{byLayer ? title : <Name>{title}</Name>}</h3>}
            {rows.map(({ index, name }) => {
              const { label } = map.groups[index]!;
              const count = against.get(index);
              return (
                <button
                  key={index}
                  type="button"
                  tabIndex={index === stop ? 0 : -1}
                  aria-label={count ? `${label}, ${t.linksAgainstOrder(count)}` : label}
                  aria-current={isChosen(index) || undefined}
                  title={count ? `${label}\n${t.linksAgainstOrder(count)}` : label}
                  onClick={() => onSelectGroup(index)}
                  onFocus={() => setFocused(index)}
                  onKeyDown={(event) => onRowKey(event, index)}
                >
                  <Name>{name}</Name>
                  {count && <span className="groups-count">{t.count(count)}</span>}
                </button>
              );
            })}
          </div>
        ))}
        {rows.length === 0 && <p className="note">{t.nothingMatches(text.trim())}</p>}
      </div>
    </section>
  );
}
