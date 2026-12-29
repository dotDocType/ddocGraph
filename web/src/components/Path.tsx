import type { ReactNode } from "react";
import type { MapData } from "../api";
import { useTexts } from "../language";
import { groupLabel } from "../model";
import type { ScreenState } from "../url";
import { Name } from "./Name";

interface Props {
  map: MapData;
  state: ScreenState;
  onRoot(): void; // to all the groups, with nothing selected
  onScope(): void; // from files back to the group they were chosen from
  onClear(): void;
}

/** Where the screen stands: all modules, one of them, its files, one of those. Every step leads back. */
export function Path({ map, state, onRoot, onScope, onClear }: Props) {
  const t = useTexts();
  const within = map.grain === "file" ? state.within : undefined;
  const names = (ids: string[], grain = map.grain): ReactNode =>
    ids.map((id, i) => (
      <span key={i} className="path-name">
        {i > 0 && <span className="path-uses"> {t.uses} </span>}
        <Name>{groupLabel(id, grain, t)}</Name>
      </span>
    ));

  const steps: { content: ReactNode; go(): void }[] = [{ content: t.grainTitle[within ?? map.grain], go: onRoot }];
  if (within) {
    steps.push({ content: names(state.scope, within), go: onScope }, { content: t.grainTitle.file, go: onClear });
  }
  const ends = state.link ?? (state.group === undefined ? [] : [state.group]);
  if (ends.length > 0) steps.push({ content: names(ends), go: onClear });

  return (
    <nav className="path" aria-label={t.whereYouAre}>
      <ol>
        {steps.map(({ content, go }, i) => (
          <li key={i}>
            {i > 0 && (
              <span className="path-slash" aria-hidden="true">
                /
              </span>
            )}
            {i < steps.length - 1 ? (
              <button type="button" onClick={go}>
                {content}
              </button>
            ) : (
              <span aria-current="page">{content}</span>
            )}
          </li>
        ))}
      </ol>
    </nav>
  );
}
