import { useState } from "react";
import type { ImpactData, MapData } from "../api";
import { useTexts } from "../language";
import { errorText, groupLabel } from "../model";
import { useAnswer, type Params } from "../useAnswer";
import { FileName, Name } from "./Name";

interface Props {
  map: MapData;
  view: Params;
  path: string;
}

/** What a change of one file reaches; asked for only on request. */
export function ImpactList(props: Props) {
  const t = useTexts();
  const [open, setOpen] = useState(false);
  return open ? (
    <Reach {...props} />
  ) : (
    <button type="button" className="button" onClick={() => setOpen(true)}>
      {t.showImpact}
    </button>
  );
}

function Reach({ map, view, path }: Props) {
  const t = useTexts();
  const { data, error } = useAnswer<ImpactData>("/api/impact", { ...view, path });
  if (error) return <p role="alert">{errorText(error, t)}</p>;
  if (!data) return <p className="note">{t.followingLinks}</p>;
  if (data.total === 0) return <p className="note">{t.noImpact}</p>;

  const label = (id: string) =>
    id === "" && !map.groups.some((group) => group.id === "")
      ? t.outsideMap
      : (map.groups.find((group) => group.id === id)?.label ?? groupLabel(id, map.grain, t));
  const list = (title: string, impact: string) => {
    const files = data.files.filter((file) => file.impact === impact);
    return files.length === 0 ? null : (
      <section>
        <h4>
          {title} ({t.count(files.length)})
        </h4>
        <ul className="rows">
          {files.map((file) => (
            <li key={file.path}>
              <FileName>{file.path}</FileName>
            </li>
          ))}
        </ul>
      </section>
    );
  };
  const may = data.groups.filter((group) => group.may > 0);
  return (
    <div className="impact">
      {list(t.mustChange, "MUST_UPDATE")}
      {list(t.shouldCheck, "SHOULD_CHECK")}
      {may.length > 0 && (
        <section>
          <h4>
            {t.mayBeAffected} ({t.count(may.reduce((sum, group) => sum + group.may, 0))})
          </h4>
          <ul className="rows">
            {may.map((group) => (
              <li key={group.id} className="row-count">
                <Name>{label(group.id)}</Name>
                <span>{t.count(group.may)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
