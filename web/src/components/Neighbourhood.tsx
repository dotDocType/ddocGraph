import { useState, type ReactNode } from "react";
import type { MapData } from "../api";
import { useTexts } from "../language";
import { neighbours, type VisibleLink } from "../model";
import { GroupName, Name } from "./Name";

const LIMIT = 5;
const ROW = 56;
const LINE = 12; // the middle of a name, where its curve starts
const WIDTH = 40; // of the curves, between the two lists of names

interface Props {
  map: MapData;
  links: VisibleLink[];
  index: number;
  onSelect(source: number, target: number): void;
  onSelectGroup(index: number): void;
}

/** The groups around one group: who uses it on the left, what it uses on the right. */
export function Neighbourhood({ map, links, index, onSelect, onSelectGroup }: Props) {
  const t = useTexts();
  const [showsAll, setShowsAll] = useState(false);
  const { usedBy, uses, more } = neighbours(links, index, showsAll ? Infinity : LIMIT);
  const all = usedBy.length + uses.length + more;
  const height = Math.max(usedBy.length, uses.length) * ROW;
  if (height === 0) return <p className="note">{t.nothingLinked}</p>;
  const heaviest = Math.max(...[...usedBy, ...uses].map((link) => link.count));

  // Half a panel is too narrow for a path, so a file or a folder shows its own name.
  const nameOf = (at: number) => {
    const { label, kind } = map.groups[at]!;
    return map.grain !== "module" && kind === "code" ? label.slice(label.lastIndexOf("/") + 1) : label;
  };
  const neighbour = (link: VisibleLink, end: "source" | "target", name: ReactNode) => {
    const { label } = map.groups[link[end]]!;
    const count = link.against ? t.edgesAgainst(link.count) : t.edges(link.count);
    const [user, used] = [map.groups[link.source]!.label, map.groups[link.target]!.label];
    return (
      <>
        <button type="button" className="around-name" aria-label={label} title={label} onClick={() => onSelectGroup(link[end])}>
          {name}
        </button>
        <button
          type="button"
          className={link.against ? "around-count is-against" : "around-count"}
          aria-label={`${count}, ${user} ${t.uses} ${used}`}
          onClick={() => onSelect(link.source, link.target)}
        >
          {count}
        </button>
      </>
    );
  };
  const list = (title: string, side: VisibleLink[], end: "source" | "target") =>
    side.length > 0 && (
      <>
        <h4>{`${title} (${t.count(side.length)})`}</h4>
        <ul className="rows">
          {side.map((link) => (
            <li key={link[end]}>{neighbour(link, end, <GroupName map={map} index={link[end]} />)}</li>
          ))}
        </ul>
      </>
    );
  const column = (title: string, side: VisibleLink[], end: "source" | "target") => (
    <div className={`around-${end}`}>
      <h4>{title}</h4>
      <ul style={{ height }}>
        {side.map((link) => (
          <li key={link[end]}>{neighbour(link, end, <Name>{nameOf(link[end])}</Name>)}</li>
        ))}
        {side.length === 0 && <li className="note">{t.nothing}</li>}
      </ul>
    </div>
  );
  const hub = { x: WIDTH / 2, y: height - 6 };
  const curve = (link: VisibleLink, i: number, x: number) => {
    const y = i * ROW + LINE;
    return (
      <g key={`${link.source}-${link.target}`} className={link.against ? "is-against" : undefined}>
        <path
          className={link.against ? "is-against" : undefined}
          d={`M${x} ${y}C${hub.x} ${y} ${hub.x} ${y} ${hub.x} ${hub.y}`}
          strokeWidth={1 + 5 * Math.sqrt(link.count / heaviest)}
        />
        <circle cx={x} cy={y} r={3} />
      </g>
    );
  };

  const drawing = () => (
    <div className="around">
      {column(t.usedBy, usedBy, "source")}
      <svg width={WIDTH} height={height} aria-hidden="true">
        {usedBy.map((link, i) => curve(link, i, 4))}
        {uses.map((link, i) => curve(link, i, WIDTH - 4))}
        <circle className="hub-node" cx={hub.x} cy={hub.y} r={5} />
      </svg>
      {column(t.usesTitle, uses, "target")}
      <p className="hub">
        <Name>{map.grain === "file" ? nameOf(index) : map.groups[index]!.label}</Name>
      </p>
    </div>
  );

  return (
    <>
      {showsAll ? (
        <div className="around-all">
          {list(t.usedBy, usedBy, "source")}
          {list(t.usesTitle, uses, "target")}
        </div>
      ) : (
        drawing()
      )}
      {(showsAll || more > 0) && (
        <button type="button" className="button" aria-expanded={showsAll} onClick={() => setShowsAll(!showsAll)}>
          {showsAll ? t.showFewer : t.showAllLinks(all)}
        </button>
      )}
    </>
  );
}
