import { useId } from "react";
import type { Family, Grain, MapData, Tier } from "../api";
import { useTexts } from "../language";
import { totals, type VisibleLink } from "../model";
import { FAMILIES, TIERS, type ScreenState } from "../url";
import { GroupList } from "./GroupList";

const GRAINS: Grain[] = ["module", "folder", "file"];

interface Props {
  map: MapData;
  links: VisibleLink[];
  state: ScreenState;
  chosen: string[];
  canOpenFiles: boolean;
  onGrain(grain: Grain): void;
  onToggle(key: Family | Tier): void;
  onTests(shown: boolean): void;
  onSelectGroup(index: number): void;
}

export function Rail({ map, links, state, chosen, canOpenFiles, onGrain, onToggle, onTests, onSelectGroup }: Props) {
  const t = useTexts();
  const why = useId();
  const grain = state.grain ?? map.grain;
  const sums = totals(map);
  const reasons: Partial<Record<Grain, string>> = {};
  if (map.single_module) reasons.module = t.singleModule;
  if (grain !== "file" && !canOpenFiles) reasons.file = t.selectFirst(grain);
  const labels: Record<Family | Tier, string> = { ...t.family, ...t.tier };

  const filter = (key: Family | Tier) => (
    <label key={key} className="check">
      <input type="checkbox" checked={!state.off.includes(key)} onChange={() => onToggle(key)} />
      <span>{labels[key]}</span>
      <span className="count">{t.count(sums[key] ?? 0)}</span>
    </label>
  );

  const tiers = TIERS.filter((tier) => tier !== "AMBIGUOUS" || sums[tier] || state.off.includes(tier));

  const changed = state.off.length + Number(state.tests);

  return (
    <nav className="rail" aria-label={t.whatIsShown}>
      <section>
        <h2>{t.groupBy}</h2>
        <div className="segments" role="group" aria-label={t.groupBy}>
          {GRAINS.map((value) => (
            <button
              key={value}
              type="button"
              aria-pressed={grain === value}
              aria-describedby={reasons[value] && `${why}-${value}`}
              disabled={reasons[value] !== undefined}
              onClick={() => onGrain(value)}
            >
              {t.grain[value]}
            </button>
          ))}
        </div>
        {GRAINS.map((value) =>
          reasons[value] ? (
            <p key={value} id={`${why}-${value}`} className="note">
              {reasons[value]}
            </p>
          ) : null,
        )}
        {/* An empty line, so that the list below does not move when the reason goes away. */}
        {grain !== "file" && canOpenFiles && (
          <p className="note" aria-hidden="true">
            &nbsp;
          </p>
        )}
      </section>
      <GroupList key={map.grain} map={map} links={links} chosen={chosen} onSelectGroup={onSelectGroup} />
      <details className="filters">
        <summary>
          {t.filters}
          {changed > 0 && <span className="count">{t.filtersChanged(changed)}</span>}
        </summary>
        <section role="group" aria-label={t.edgesShown}>
          <h2>{t.edgesShown}</h2>
          {FAMILIES.map(filter)}
        </section>
        <section role="group" aria-label={t.evidence}>
          <h2>{t.evidence}</h2>
          {tiers.map(filter)}
          <p className="note">{tiers.map((tier) => t.tierMeaning[tier]).join(" ")}</p>
        </section>
        <section role="group" aria-label={t.filesTitle}>
          <h2>{t.filesTitle}</h2>
          <label className="check">
            <input type="checkbox" checked={state.tests} onChange={(event) => onTests(event.target.checked)} />
            <span>{t.includeTests}</span>
            {!state.tests && <span className="count">{t.count(map.hidden["test_file"] ?? 0)}</span>}
          </label>
        </section>
      </details>
    </nav>
  );
}
