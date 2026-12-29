import type { MapData } from "../api";
import { useTexts } from "../language";
import { mostAgainst, type VisibleLink } from "../model";
import { breakable, GroupName, UsesIcon } from "./Name";

const LIMIT = 8;

interface Props {
  map: MapData;
  links: VisibleLink[];
  onSelect(source: number, target: number): void;
  onSelectGroup(index: number): void;
}

/** The group that takes part in most links against the order. */
export function MostAgainst({ map, links, onSelectGroup }: Omit<Props, "onSelect">) {
  const t = useTexts();
  const against = links.filter((link) => link.against).length;
  const most = mostAgainst(links);
  if (!most || against < 2) return null;
  return (
    <p className="most-against">
      <button type="button" className="name-button" onClick={() => onSelectGroup(most.index)}>
        {breakable(map.groups[most.index]!.label)}
      </button>{" "}
      {t.mostAgainst(most.links, against)}
    </p>
  );
}

/** What to look at first, while nothing is selected. */
export function Overview({ map, links, onSelect, onSelectGroup }: Props) {
  const t = useTexts();
  const against = links.filter((link) => link.against);
  const shown = (against.length > 0 ? against : [...links]).sort((a, b) => b.count - a.count).slice(0, LIMIT);
  return (
    <>
      <div>
        <h2>{against.length > 0 ? t.heaviestAgainst : t.heaviest}</h2>
        <p className="muted">{t.whatToSelect(map.grain)}</p>
      </div>
      <MostAgainst map={map} links={links} onSelectGroup={onSelectGroup} />
      <ul className="rows">
        {shown.map(({ source, target, count }) => (
          <li key={`${source}-${target}`}>
            <button type="button" className="row-button edge" onClick={() => onSelect(source, target)}>
              <GroupName map={map} index={source} />{" "}
              <span className="edge-target">
                <UsesIcon /> <GroupName map={map} index={target} />
              </span>{" "}
              <span className="muted">{t.edges(count)}</span>
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}
