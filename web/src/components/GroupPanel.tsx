import { useEffect, useRef, useState } from "react";
import type { GroupData, MapData } from "../api";
import { useTexts } from "../language";
import { errorText, type VisibleLink } from "../model";
import { useAnswer, type Params } from "../useAnswer";
import { ImpactList } from "./ImpactList";
import { breakable, FileName } from "./Name";
import { Neighbourhood } from "./Neighbourhood";

const FEW = 20; // files before all are asked for

interface Props {
  map: MapData;
  view: Params;
  index: number;
  links: VisibleLink[];
  file: string | undefined; // the file that was searched for
  onOpenFiles(): void;
  onSelectLink(source: number, target: number): void;
  onSelectGroup(index: number): void;
}

export function GroupPanel({ map, view, index, links, file, onOpenFiles, onSelectLink, onSelectGroup }: Props) {
  const t = useTexts();
  const group = map.groups[index]!;
  const { data, error } = useAnswer<GroupData>("/api/group", { ...view, id: group.id });
  const [picked, setPicked] = useState(file);
  const open = picked ?? (data?.files.length === 1 ? data.files[0]!.path : undefined);
  const files = data?.files ?? [];
  const [asked, setAsked] = useState<boolean>();
  const showsAll = asked ?? files.findIndex(({ path }) => path === file) >= FEW;
  // The searched file can stand far down a long list.
  const found = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (file !== undefined && data) found.current?.scrollIntoView?.({ block: "center" });
  }, [file, data]);
  const size = group.kind === "tables" ? t.tables(group.files) : t.files(group.files);
  const cycle = group.cycle === null ? t.notInCycle : t.insideCycle(map.cycles[group.cycle]!, map.grain);

  return (
    <>
      <div>
        <h2 className="names">{breakable(group.label)}</h2>
        <p className="muted">
          {map.grain === "file" ? t.layer(group.layer) : t.inLayer(size, group.layer)}, {cycle}
        </p>
      </div>
      {map.grain !== "file" && (
        <button type="button" className="action" onClick={onOpenFiles}>
          {t.openFiles}
        </button>
      )}
      <section>
        <h3>{t.around}</h3>
        <Neighbourhood map={map} links={links} index={index} onSelect={onSelectLink} onSelectGroup={onSelectGroup} />
      </section>
      <section>
        <h3>{map.grain === "file" ? t.impact : t.mostUsedFirst}</h3>
        {error && <p role="alert">{errorText(error, t)}</p>}
        {!data && !error && <p className="note">{t.readingFiles}</p>}
        <ul className="rows">
          {(showsAll ? files : files.slice(0, FEW)).map(({ path, used_by, uses }) => (
            <li key={path} ref={path === file ? found : undefined}>
              <button
                type="button"
                className="row-button"
                aria-expanded={path === open}
                onClick={() => setPicked(path === open ? "" : path)}
              >
                <FileName>{path}</FileName>{" "}
                <span className="muted">{t.usage(used_by, uses)}</span>
              </button>
              {path === open && <ImpactList map={map} view={view} path={path} />}
            </li>
          ))}
        </ul>
        {files.length > FEW && (
          <button type="button" className="button" aria-expanded={showsAll} onClick={() => setAsked(!showsAll)}>
            {showsAll ? t.showFewer : t.showAllFiles(files.length)}
          </button>
        )}
      </section>
    </>
  );
}
