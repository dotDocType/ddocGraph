import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
} from "react";
import type { MapData } from "../api";
import { useTexts } from "../language";
import { cellAt, cellSizes, cycleLabel, fitCell, layerBands, markNear, nextMark, type Arrow, type Cell } from "../matrix";
import { linkSentence, type VisibleLink } from "../model";
import { Name } from "./Name";
import { Zoom } from "./Zoom";

const STRIP = 16; // the layer strip and the space beside it
const NAMED = 12; // px per cell from which the rows show their names
const LABELS_WIDTH = 84;
const SIZES_WIDTH = 164; // layer labels with their number of groups, in the longest language
const NAMES_WIDTH = 220;
const WIDEST = 420;
const CODE_LETTER = 7.6; // px, a letter of a name
const LABEL_HEIGHT = 16;
const HERE = 20; // the height of the name beside the selected row
const LETTER = 7.5; // px, a little more than the mean letter of a cycle label

interface Props {
  map: MapData;
  links: VisibleLink[];
  selected: Cell | undefined; // a group is selected as its own row and column
  onSelect(source: number, target: number): void;
  onSelectGroup(index: number): void;
  onClear(): void;
  tools?: HTMLElement | null; // where the zoom buttons go
}

/** A square per link; heavier links are larger. */
function squares(links: VisibleLink[], cell: number, heaviest: number): string {
  return links
    .map(({ source, target, count }) => {
      const side = Math.min(cell - Math.min(1, cell / 8), 4 + 0.55 * cell) * (0.5 + (0.5 * Math.log1p(count)) / Math.log1p(heaviest));
      const x = (target * cell + (cell - side) / 2).toFixed(1);
      const y = (source * cell + (cell - side) / 2).toFixed(1);
      return `M${x} ${y}h${side.toFixed(1)}v${side.toFixed(1)}h-${side.toFixed(1)}z`;
    })
    .join("");
}

const Marks = memo(function Marks({ links, cell, selected }: { links: VisibleLink[]; cell: number; selected?: Cell }) {
  const paths = useMemo(() => {
    const heaviest = links.reduce((most, link) => Math.max(most, link.count), 1);
    const lit = (link: VisibleLink) => selected && (link.source === selected[0] || link.target === selected[1]);
    return [false, true].flatMap((against) =>
      [false, true].map((isLit) => ({
        className: `mark ${against ? "mark-against" : "mark-with"} ${isLit ? "is-lit" : ""}`,
        d: squares(links.filter((link) => link.against === against && Boolean(lit(link)) === isLit), cell, heaviest),
      })),
    );
  }, [links, cell, selected]);
  return paths.map(({ className, d }) => d && <path key={className} className={className} d={d} />);
});

export function Matrix({ map, links, selected, onSelect, onSelectGroup, onClear, tools }: Props) {
  const t = useTexts();
  const n = map.groups.length;
  const scroller = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ width: 0, height: 0 });
  const [zoom, setZoom] = useState<number>(); // px per cell, when larger than the fit
  const [hover, setHover] = useState<Cell>();
  const [hoverGroup, setHoverGroup] = useState<number>(); // the row beside which the pointer stands
  const [cursor, setCursor] = useState<Cell>();
  const [cut, setCut] = useState({ right: false, bottom: false }); // where the matrix goes on outside the window

  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry!.contentRect;
      setBox({ width, height });
    });
    observer.observe(scroller.current!.parentElement!);
    return () => observer.disconnect();
  }, []);

  // Names need more width, so the fit is taken again without them when they would make the cells too small.
  const height = box.height - STRIP;
  const longest = useMemo(() => Math.max(0, ...map.groups.map((group) => group.label.length)), [map]);
  const namesWidth = Math.min(WIDEST, Math.ceil(longest * CODE_LETTER) + 2 * STRIP);
  const leastNames = Math.min(NAMES_WIDTH, namesWidth);
  const named = fitCell(box.width - leastNames, height, n);
  const fit = named >= NAMED ? named : Math.min(fitCell(box.width - LABELS_WIDTH, height, n), NAMED - 0.01);
  const cell = zoom && zoom > fit ? zoom : fit;
  const sizes = cellSizes(fit);
  const step = sizes.indexOf(cell);
  const showNames = cell >= NAMED;
  const side = cell * n;
  const pad = showNames ? -1 : 3; // the frame of a small cell stands around it
  const room = Math.floor(box.width - side);
  const hasSizes = !showNames && room >= SIZES_WIDTH;
  const gutter = showNames ? Math.max(leastNames, Math.min(namesWidth, room)) : hasSizes ? SIZES_WIDTH : LABELS_WIDTH;

  const [row, column] = selected ?? [];
  const gap = row === column ? 0 : 4; // room for the frame of a selected mark
  const above = (row ?? 0) * cell - HERE - gap;
  const hereTop = above >= 0 ? above : ((row ?? 0) + 1) * cell + gap;
  const chosen = useMemo<Cell | undefined>(
    () => (row === undefined || column === undefined ? undefined : [row, column]),
    [row, column],
  );
  const shown = cursor ?? chosen;
  const hoveredLink = hover && links.find((link) => link.source === hover[0] && link.target === hover[1]);
  const cursorLink = cursor && links.find((link) => link.source === cursor[0] && link.target === cursor[1]);

  const reveal = useCallback(
    (target: Cell) => {
      const view = scroller.current!;
      const room = { x: view.clientWidth - gutter, y: view.clientHeight - STRIP };
      const x = target[1] * cell;
      const y = target[0] * cell;
      if (x < view.scrollLeft || x + cell > view.scrollLeft + room.x) view.scrollLeft = x - room.x / 2;
      if (y < view.scrollTop || y + cell > view.scrollTop + room.y) view.scrollTop = y - room.y / 2;
    },
    [cell, gutter, box], // the room also changes when the details open beside the matrix
  );
  const target = shown?.join();
  useEffect(() => {
    if (target) reveal(target.split(",").map(Number) as Cell);
  }, [target, reveal]);

  const updateCut = useCallback(() => {
    const view = scroller.current!;
    const right = view.scrollLeft + view.clientWidth < view.scrollWidth - 1;
    const bottom = view.scrollTop + view.clientHeight < view.scrollHeight - 1;
    setCut((last) => (last.right === right && last.bottom === bottom ? last : { right, bottom }));
  }, []);
  useLayoutEffect(updateCut, [updateCut, box, cell, gutter, n]);

  // Another map or selection makes the place of the keyboard meaningless.
  useEffect(() => setCursor(undefined), [map, chosen]);

  function pointed(event: { clientX: number; clientY: number; currentTarget: Element }) {
    const frame = event.currentTarget.getBoundingClientRect();
    return markNear(links, event.clientX - frame.left, event.clientY - frame.top, cell);
  }
  function groupBeside(event: { clientY: number; currentTarget: Element }) {
    return cellAt(0, event.clientY - event.currentTarget.getBoundingClientRect().top, cell, n)?.[0];
  }
  const isMark = (at: Cell) => links.some((link) => link.source === at[0] && link.target === at[1]);

  function onPointerMove(event: PointerEvent) {
    const at = pointed(event);
    if (at?.join() !== hover?.join()) setHover(at);
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key.startsWith("Arrow") && links.length > 0) {
      event.preventDefault();
      const start = cursor ?? (chosen && isMark(chosen) ? chosen : undefined);
      setCursor(start ? nextMark(links, start, event.key as Arrow) : [links[0]!.source, links[0]!.target]);
    } else if (event.key === "Enter" && cursor) {
      event.preventDefault(); // or the same key press reaches the panel that opens
      onSelect(...cursor);
    } else if (event.key === "Escape") {
      setCursor(undefined);
      onClear();
    }
  }

  const bands = layerBands(map);
  const cycles = map.cycles.map((size, index) => ({
    size,
    start: map.groups.findIndex((group) => group.cycle === index),
  }));
  let lastLabel = -LABEL_HEIGHT;
  return (
    <div className="matrix">
      <Zoom
        tools={tools}
        onOut={step > 0 ? () => setZoom(sizes[step - 1]) : undefined}
        onIn={step < sizes.length - 1 ? () => setZoom(sizes[step + 1]) : undefined}
      />
      <div className="matrix-scroll" ref={scroller} onScroll={updateCut}>
        <div
          className="matrix-plane"
          style={{ gridTemplate: `${STRIP}px ${side}px / ${gutter}px ${side}px`, width: gutter + side }}
        >
          <div className="matrix-corner" />
          <svg className="matrix-top" width={side} height={STRIP} aria-hidden="true">
            {bands.map(({ layer, start, size }, i) => (
              <rect key={layer} className={`band-${i % 2}`} x={start * cell} width={size * cell - 1} height={STRIP / 2} />
            ))}
          </svg>
          <div
            className="matrix-side"
            onClick={(event) => {
              const group = groupBeside(event);
              if (group !== undefined) onSelectGroup(group);
            }}
            onPointerMove={(event) => setHoverGroup(showNames ? undefined : groupBeside(event))}
            onPointerLeave={() => setHoverGroup(undefined)}
          >
            {showNames
              ? map.groups.map((group, i) => (
                  <div
                    key={group.id}
                    className={`matrix-name ${i === row || i === column ? "is-lit" : ""}`}
                    style={{ height: cell, fontSize: Math.min(12.5, cell - 1) }}
                  >
                    <Name>{group.label}</Name>
                  </div>
                ))
              : bands.map(({ layer, start, size }) => {
                  const middle = Math.max((start + size / 2) * cell, LABEL_HEIGHT / 2);
                  if (middle - lastLabel < LABEL_HEIGHT) return null;
                  lastLabel = middle;
                  return (
                    <div key={layer} className="matrix-layer" style={{ top: middle }}>
                      {t.layer(layer)}
                      {hasSizes && ` · ${t.groups(size, map.grain)}`}
                    </div>
                  );
                })}
            <svg className="matrix-strip" width={STRIP / 2} height={side} aria-hidden="true">
              {bands.map(({ layer, start, size }, i) => (
                <rect key={layer} className={`band-${i % 2}`} y={start * cell} width={STRIP / 2} height={size * cell - 1} />
              ))}
            </svg>
            {!showNames && chosen && map.groups[chosen[0]] && (
              <div
                className="matrix-here"
                style={{ top: hereTop, height: HERE, maxWidth: box.width - gutter }}
              >
                <Name>{map.groups[chosen[0]]!.label}</Name>
              </div>
            )}
          </div>
          <svg
            className={`matrix-marks ${chosen ? "has-selection" : ""}`}
            width={side}
            height={side}
            role="application"
            tabIndex={0}
            aria-label={t.matrixHelp}
            onClick={(event) => {
              const at = pointed(event);
              if (at) onSelect(...at);
              else if (chosen) onClear();
            }}
            onPointerMove={onPointerMove}
            onPointerLeave={() => setHover(undefined)}
            onKeyDown={onKeyDown}
          >
            <rect className="paper" width={side} height={side} />
            {cycles.map(({ size, start }) => (
              <rect key={start} className="cycle" x={start * cell} y={start * cell} width={size * cell} height={size * cell} />
            ))}
            {chosen && (
              <>
                <rect className="lit-band" y={chosen[0] * cell} width={side} height={cell} />
                <rect className="lit-band" x={chosen[1] * cell} width={cell} height={side} />
              </>
            )}
            <path className="diagonal" d={`M0 0L${side} ${side}`} />
            <Marks links={links} cell={cell} {...(chosen && { selected: chosen })} />
            {cycles.map(({ size, start }) => {
              const label = t.cycleOf(size, map.grain);
              const place = cycleLabel(start * cell, (start + size) * cell, side, label.length * LETTER, box.width - gutter);
              return size * cell < 48 || !place ? null : (
                <text key={start} className="cycle-label" x={place.x} y={place.y} textAnchor={place.anchor}>
                  {label}
                </text>
              );
            })}
            {hover && (
              <rect
                className="cursor is-hover"
                x={hover[1] * cell - pad}
                y={hover[0] * cell - pad}
                width={cell + 2 * pad}
                height={cell + 2 * pad}
              />
            )}
            {shown && shown[0] !== shown[1] && (
              <rect
                className="cursor"
                x={shown[1] * cell - pad}
                y={shown[0] * cell - pad}
                width={cell + 2 * pad}
                height={cell + 2 * pad}
              />
            )}
          </svg>
        </div>
      </div>
      {cut.right && <div className="cut cut-right" aria-hidden="true" />}
      {cut.bottom && <div className="cut cut-bottom" aria-hidden="true" />}
      {hoverGroup !== undefined && map.groups[hoverGroup] && (
        <div
          className="tooltip"
          role="tooltip"
          style={{ left: gutter + 4, top: STRIP + hoverGroup * cell - (scroller.current?.scrollTop ?? 0) - 8 }}
        >
          <b>{map.groups[hoverGroup].label}</b>
        </div>
      )}
      {hover && hoveredLink && (
        <Tooltip
          source={map.groups[hover[0]]!.label}
          target={map.groups[hover[1]]!.label}
          count={hoveredLink.count}
          x={gutter + (hover[1] + 1) * cell - (scroller.current?.scrollLeft ?? 0)}
          y={STRIP + (hover[0] + 1) * cell - (scroller.current?.scrollTop ?? 0)}
          box={box}
        />
      )}
      <p className="visually-hidden" role="status">
        {cursorLink && linkSentence(map, cursorLink, t)}
      </p>
    </div>
  );
}

interface TooltipProps {
  source: string;
  target: string;
  count: number;
  x: number;
  y: number;
  box: { width: number; height: number };
}

/** Both names and the count, beside the cell and inside the matrix. */
function Tooltip({ source, target, count, x, y, box }: TooltipProps) {
  const t = useTexts();
  const place = {
    ...(x > box.width / 2 ? { right: box.width - x + 24 } : { left: x + 8 }),
    ...(y > box.height / 2 ? { bottom: box.height - y + 24 } : { top: y + 8 }),
  };
  return (
    <div className="tooltip" role="tooltip" style={place}>
      <b>{source}</b>
      <span>{t.uses}</span>
      <b>{target}</b>
      <span>{t.edges(count)}</span>
    </div>
  );
}
