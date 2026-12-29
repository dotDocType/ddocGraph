import { useEffect, useMemo, useRef, useState } from "react";
import type { Family, Grain, MapAnswer, MapData, Tier } from "./api";
import { Constellation } from "./components/Constellation";
import { CopyButton } from "./components/CopyButton";
import { Details } from "./components/Details";
import { GroupPanel } from "./components/GroupPanel";
import { Header } from "./components/Header";
import { LinkPanel } from "./components/LinkPanel";
import { LinkTable } from "./components/LinkTable";
import { Matrix } from "./components/Matrix";
import { Notice } from "./components/Notice";
import { MostAgainst, Overview } from "./components/Overview";
import { Path } from "./components/Path";
import { Rail } from "./components/Rail";
import { Search } from "./components/Search";
import { useFreshness, useScreenState, useStatus, useWidth } from "./hooks";
import { useTexts } from "./language";
import { errorText, groupLabel, headline, hiddenEdges, visibleLinks, withLabels } from "./model";
import type { Texts } from "./texts/en";
import type { ScreenState } from "./url";
import { useAnswer, type Params } from "./useAnswer";

const NOTHING = { link: undefined, group: undefined };
const WHOLE = { grain: undefined, within: undefined, scope: [], ...NOTHING };

function viewParams({ grain, within, scope, tests }: ScreenState): Params {
  return { ...(grain && { grain }), ...(within && { within }), scope, tests: tests ? "1" : "0" };
}

function context(map: MapData, { scope, within }: ScreenState, t: Texts): string {
  if (map.grain === "file") {
    const [first, second] = scope.map((id) => groupLabel(id, within!, t));
    return second === undefined ? t.filesOf(first!) : t.filesLinking(first!, second);
  }
  const [largest] = map.cycles;
  return largest ? `${t.order(map.grain)} ${t.largestCycle(largest, map.grain)}` : t.order(map.grain);
}

// A selection that was cleared because the map does not have it.
interface Gone {
  ids: string[]; // the groups that are missing, or both ends of a missing link
  isLink: boolean;
  grain: Grain;
  isNewer: boolean; // the map comes from a newer build than the one that had the selection
}

function goneText({ ids, isLink, grain, isNewer }: Gone, t: Texts): string {
  const names = ids.map((id) => groupLabel(id, grain, t));
  if (isLink) return isNewer ? t.noLongerUses(names[0]!, names[1]!) : t.doesNotUse(names[0]!, names[1]!);
  return isNewer ? t.noLongerInGraph(names) : t.notOnMap(names);
}

export function App() {
  const t = useTexts();
  const [state, change] = useScreenState();
  const [attempt, setAttempt] = useState(0);
  const { data: answer, error, loading } = useAnswer<MapAnswer>("/api/map", viewParams(state), attempt);
  const map = useMemo(() => answer && withLabels(answer, t), [answer, t]);
  const { status, ask, isRebuilt } = useStatus(map?.build_id);
  const [freshness, check] = useFreshness(map !== undefined, attempt);
  const links = useMemo(() => (map ? visibleLinks(map, state.off) : []), [map, state.off]);

  const wide = useWidth(1000); // the matrix needs room, so a narrower window starts with the table
  const roomy = useWidth(1300); // room for the details beside the matrix even when nothing is selected
  const [asked, setAsked] = useState<"matrix" | "constellation" | "table">();
  const shape = asked ?? (wide ? "matrix" : "table");
  const [tools, setTools] = useState<HTMLElement | null>(null);
  const [found, setFound] = useState<{ group: string; file: string }>(); // the file that was searched for
  const [gone, setGone] = useState<Gone>();

  const ends = state.link ?? (state.group === undefined ? [] : [state.group]);
  const places = ends.map((id) => map?.groups.findIndex((group) => group.id === id) ?? -1);
  const areOnMap = places.length > 0 && !places.includes(-1);
  const isOnMap =
    areOnMap && (!state.link || map!.links.some((l) => l.source === places[0] && l.target === places[1]));
  const selected: [number, number] | undefined = isOnMap ? [places[0]!, places.at(-1)!] : undefined;

  // A selection that the current map does not have is cleared, and the screen says so.
  const seenIn = useRef<string>(undefined); // the build in which the selection was last on the map
  const missing = map && !loading && !error ? ends.filter((_, i) => places[i] === -1) : [];
  const hasLostLink = map !== undefined && !loading && !error && areOnMap && !isOnMap;
  const lost = JSON.stringify(hasLostLink ? ends : missing);
  const build = loading ? undefined : map?.build_id;
  useEffect(() => {
    if (!build) return;
    const isNewer = seenIn.current !== undefined && seenIn.current !== build;
    if (hasLostLink || missing.length > 0) {
      setGone({ ids: hasLostLink ? ends : missing, isLink: hasLostLink, grain: map!.grain, isNewer });
      change(NOTHING);
    }
    seenIn.current = build;
  }, [build, hasLostLink, lost]);

  function reload() {
    setAttempt((n) => n + 1);
    ask();
  }

  function openGrain(grain: Grain) {
    if (grain !== "file") {
      change({ ...WHOLE, grain }, "push");
    } else if (map && map.grain !== "file" && isOnMap) {
      change({ ...WHOLE, grain, within: map.grain, scope: ends }, "push");
    }
  }

  /** From files back to the groups they were chosen from. */
  function leaveFiles() {
    const [first, second] = state.scope;
    const selection = second === undefined ? { group: first } : { link: [first!, second] as [string, string] };
    change({ ...WHOLE, grain: state.within, ...selection }, "push");
  }

  function toggle(key: Family | Tier) {
    change({ off: state.off.includes(key) ? state.off.filter((k) => k !== key) : [...state.off, key] });
  }

  /** Every new selection is a step that Back retraces. */
  function select(next: { link: [string, string] | undefined; group: string | undefined }) {
    setGone(undefined);
    const isSame = JSON.stringify([next.link, next.group]) === JSON.stringify([state.link, state.group]);
    if (!isSame) change(next, "push");
  }
  const clear = () => select(NOTHING);
  const selectLink = (source: number, target: number) =>
    select({ link: [map!.groups[source]!.id, map!.groups[target]!.id], group: undefined });
  const selectGroup = (id: string) => select({ group: id, link: undefined });
  const selectAt = (index: number) => selectGroup(map!.groups[index]!.id);

  const finding = map && headline(map, links, t);
  const hidden = map ? hiddenEdges(map, state.off) : 0;
  const view = map && { ...viewParams(state), grain: map.grain };
  const subject = map ? JSON.stringify([map.build_id, view, ends, found?.file]) : "";

  const problem = error && (
    <section className="problem" role="alert">
      <h1>{errorText(error, t)}</h1>
      {error.buildCommand && (
        <>
          <p>{t.runCommand}</p>
          <pre>{error.buildCommand}</pre>
        </>
      )}
      <div className="buttons">
        {(error.code === "bad_request" || error.code === "too_many_files") && state.within ? (
          <button type="button" className="action" onClick={leaveFiles}>
            {t.backTo(state.within)}
          </button>
        ) : (
          <button type="button" className="action" onClick={reload}>
            {t.tryAgain}
          </button>
        )}
        {error.buildCommand && <CopyButton text={error.buildCommand} />}
      </div>
    </section>
  );

  const shapes = wide
    ? (["matrix", "constellation", "table"] as const)
    : (["table", "matrix", "constellation"] as const);
  const chart = map && finding && (
    <>
      <Path
        map={map}
        state={state}
        onRoot={() => openGrain(map.grain === "file" ? state.within! : map.grain)}
        onScope={leaveFiles}
        onClear={clear}
      />
      <div className="finding">
        <div>
          <h1>
            <span className={links.some((link) => link.against) ? "lead-against" : undefined}>{finding.lead}</span>{" "}
            {finding.rest}
          </h1>
          <p className="context">
            {context(map, state, t)}
            {shape === "matrix" && links.length > 0 && ` ${t.howToRead}`}
            {shape === "constellation" &&
              links.length > 0 &&
              ` ${t.howToReadStars(map.grain, links.some((link) => link.against))}`}
            {hidden > 0 && ` ${t.hiddenEdges(hidden)}`}
          </p>
          {!roomy && (
            <MostAgainst map={map} links={links} onSelectGroup={selectAt} />
          )}
        </div>
        <div className="tools">
          <div className="tools-slot" ref={setTools} />
          <div className="segments" role="group" aria-label={t.showAs}>
            {shapes.map((value) => (
              <button key={value} type="button" aria-pressed={shape === value} onClick={() => setAsked(value)}>
                {t[value]}
              </button>
            ))}
          </div>
        </div>
      </div>
      {links.length === 0 ? (
        map.links.length > 0 && (
          <button type="button" className="action" onClick={() => change({ off: [] })}>
            {t.showAll}
          </button>
        )
      ) : shape === "matrix" ? (
        <Matrix
          map={map}
          links={links}
          selected={selected}
          onSelect={selectLink}
          onSelectGroup={selectAt}
          onClear={clear}
          tools={tools}
        />
      ) : shape === "constellation" ? (
        <Constellation
          key={JSON.stringify([map.build_id, viewParams(state)])}
          map={map}
          links={links}
          selected={selected}
          hasWheel={wide}
          onSelect={selectLink}
          onSelectGroup={selectAt}
          onClear={clear}
          tools={tools}
        />
      ) : (
        <LinkTable map={map} links={links} selected={state.link} onSelect={selectLink} />
      )}
    </>
  );

  let panel = null;
  if (map && view && !error) {
    if (selected && state.link) {
      panel = (
        <LinkPanel
          key={`${subject}${state.off.join()}`}
          map={map}
          view={view}
          source={selected[0]}
          target={selected[1]}
          off={state.off}
          onOpenFiles={() => openGrain("file")}
          onSelectGroup={selectAt}
        />
      );
    } else if (selected) {
      panel = (
        <GroupPanel
          key={subject}
          map={map}
          view={view}
          index={selected[0]}
          links={links}
          file={found?.group === state.group ? found?.file : undefined}
          onOpenFiles={() => openGrain("file")}
          onSelectLink={selectLink}
          onSelectGroup={selectAt}
        />
      );
    } else if (roomy && links.length > 0) {
      panel = (
        <Overview
          map={map}
          links={links}
          onSelect={selectLink}
          onSelectGroup={selectAt}
        />
      );
    }
  }

  const rail = map && (
    <Rail
      map={map}
      links={links}
      state={state}
      chosen={ends}
      canOpenFiles={isOnMap}
      onGrain={openGrain}
      onToggle={toggle}
      onTests={(tests) => change({ tests })}
      onSelectGroup={selectAt}
    />
  );

  return (
    <div className={!map && error ? "screen is-empty" : "screen"}>
      <Header status={status} freshness={freshness} onCheck={check}>
        {map && view && (
          <Search
            map={map}
            view={view}
            onPick={(group, file) => {
              setFound(file === undefined ? undefined : { group, file });
              selectGroup(group);
            }}
          />
        )}
      </Header>
      {!rail ? (
        !error && <div className="rail" />
      ) : wide ? (
        rail
      ) : (
        <details className="folded">
          <summary>{t.listAndFilters(map!.grain)}</summary>
          {rail}
        </details>
      )}
      <main className="main" aria-busy={loading}>
        {isRebuilt && (
          <Notice action={t.reload} onAction={reload}>
            {t.rebuilt}
          </Notice>
        )}
        {gone && (
          <Notice action={t.dismiss} onAction={() => setGone(undefined)}>
            {goneText(gone, t)}
          </Notice>
        )}
        {problem ?? chart ?? (
          <>
            <p className="visually-hidden" role="status">
              {t.readingGraph}
            </p>
            <div className="skeleton" aria-hidden="true" />
          </>
        )}
      </main>
      {(panel || (roomy && !map && !error)) && (
        <Details isOver={!wide} subject={subject} canClear={selected !== undefined} onClose={clear}>
          {panel}
        </Details>
      )}
    </div>
  );
}
