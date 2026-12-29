import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from "react";
import type { MapData } from "../api";
import { layout, linkNear, placeLabels, shortName, starNear, type Star } from "../constellation";
import { useTexts } from "../language";
import type { VisibleLink } from "../model";
import { Zoom } from "./Zoom";

const MARGIN = 28; // px around the drawing, for the names at the edge
const LARGEST = 1.6; // screen px per unit of the layout, for a map of few groups
const MOST = 8; // times the size that fits the window
const STEP = 1.5;
const DRAG = 4; // px that the pointer moves before a click is a drag

interface Props {
  map: MapData;
  links: VisibleLink[];
  selected: [number, number] | undefined; // a group is selected as [group, group]
  hasWheel: boolean; // the wheel zooms; on a page that scrolls it must not
  onSelect(source: number, target: number): void;
  onSelectGroup(index: number): void;
  onClear(): void;
  tools?: HTMLElement | null; // where the zoom buttons go
}

const line = (stars: Star[], { source, target }: VisibleLink) => {
  const [a, b] = [stars[source]!, stars[target]!];
  return `M${a.x.toFixed(1)} ${a.y.toFixed(1)}L${b.x.toFixed(1)} ${b.y.toFixed(1)}`;
};

/** A triangle that touches the star that is used. */
function arrow(stars: Star[], { source, target }: VisibleLink): string {
  const [a, b] = [stars[source]!, stars[target]!];
  const length = Math.hypot(b.x - a.x, b.y - a.y) || 1;
  const [ux, uy] = [(b.x - a.x) / length, (b.y - a.y) / length];
  const tip = b.r + 2;
  const at = (back: number, aside: number) =>
    `${(b.x - ux * back - uy * aside).toFixed(1)} ${(b.y - uy * back + ux * aside).toFixed(1)}`;
  return `M${at(tip, 0)}L${at(tip + 8, 3.5)}L${at(tip + 8, -3.5)}z`;
}

/** The links: one path per colour, and the lit ones above the others with their arrows. */
const Rays = memo(function Rays({ stars, links, lit }: { stars: Star[]; links: VisibleLink[]; lit: VisibleLink[] }) {
  const colour = (against: boolean) => (against ? "is-against" : "");
  const isLit = new Set(lit);
  return (
    <>
      {[false, true].map((against) => {
        const d = links.filter((l) => l.against === against && !isLit.has(l)).map((l) => line(stars, l)).join("");
        return d && <path key={String(against)} className={`ray ${colour(against)}`} d={d} />;
      })}
      {[false, true].map((against) => {
        const some = lit.filter((l) => l.against === against);
        return (
          some.length > 0 && (
            <g key={String(against)}>
              <path className={`ray is-lit ${colour(against)}`} d={some.map((l) => line(stars, l)).join("")} />
              <path className={`arrow ${colour(against)}`} d={some.map((l) => arrow(stars, l)).join("")} />
            </g>
          )
        );
      })}
    </>
  );
});

/** The map as stars and lines. The list of groups and the link table give the same data to the keyboard. */
export function Constellation({ map, links, selected, hasWheel, onSelect, onSelectGroup, onClear, tools }: Props) {
  const t = useTexts();
  const scroller = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ width: 0, height: 0 });
  const [zoom, setZoom] = useState(1);
  const [hover, setHover] = useState<number>();
  const drag = useRef<{ x: number; y: number; left: number; top: number; moved: boolean }>(undefined);
  const focus = useRef<{ x: number; y: number }>(undefined); // the point of the window that a zoom keeps in place

  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry!.contentRect;
      setBox({ width, height });
    });
    observer.observe(scroller.current!.parentElement!);
    return () => observer.disconnect();
  }, []);

  const sky = useMemo(() => layout(map), [map]);
  const width = box.width * zoom;
  const height = box.height * zoom;
  const stars = useMemo(() => {
    const fit = Math.max(
      0,
      Math.min(LARGEST, (box.width - 2 * MARGIN) / sky.width, (box.height - 2 * MARGIN) / sky.height),
    );
    const scale = fit * zoom;
    // The stars grow less than the space between them, so a zoom takes a knot apart.
    return sky.stars.map(({ x, y, r }) => ({
      x: width / 2 + (x - sky.width / 2) * scale,
      y: height / 2 + (y - sky.height / 2) * scale,
      r: Math.max(2.5, r * fit) * Math.sqrt(zoom),
    }));
  }, [sky, box, zoom, width, height]);

  const [from, to] = selected ?? [];
  const lit = useMemo(
    () =>
      from === undefined
        ? []
        : links.filter(({ source, target }) =>
            from === to ? source === from || target === from : source === from && target === to,
          ),
    [links, from, to],
  );
  const near = useMemo(
    () => new Set([from, to, ...lit.flatMap(({ source, target }) => [source, target])]),
    [from, to, lit],
  );

  const labels = useMemo(() => {
    const names = map.groups.map(({ label }) => shortName(label, map.grain));
    const degree = map.groups.map(() => 0);
    for (const { source, target } of links) {
      degree[source]! += 1;
      degree[target]! += 1;
    }
    const rank = (i: number) => (i === from || i === to ? Infinity : degree[i]!);
    const order = map.groups
      .map((_, i) => i)
      .filter((i) => from === undefined || near.has(i))
      .sort((a, b) => (rank(a) === rank(b) ? a - b : rank(b) - rank(a)));
    return box.width === 0 ? [] : placeLabels(stars, names, order, width, height);
  }, [map, links, stars, near, from, to, box, width, height]);

  function zoomTo(next: number, at = { x: box.width / 2, y: box.height / 2 }) {
    focus.current = at;
    setZoom(Math.min(MOST, Math.max(1, next)));
  }

  const last = useRef(zoom);
  useLayoutEffect(() => {
    const view = scroller.current!;
    const { x, y } = focus.current ?? { x: 0, y: 0 };
    const ratio = zoom / last.current;
    view.scrollLeft = (view.scrollLeft + x) * ratio - x;
    view.scrollTop = (view.scrollTop + y) * ratio - y;
    last.current = zoom;
  }, [zoom]);

  // React listens to the wheel passively, and then the page would scroll or zoom as well.
  const onWheel = useRef<(event: WheelEvent) => void>(undefined);
  onWheel.current = (event) => {
    if (!hasWheel && !event.ctrlKey) return;
    event.preventDefault();
    const frame = scroller.current!.getBoundingClientRect();
    const speed = event.ctrlKey ? 0.01 : 0.002; // a pinch on a trackpad comes in small steps
    zoomTo(zoom * Math.exp(-event.deltaY * speed), { x: event.clientX - frame.left, y: event.clientY - frame.top });
  };
  useEffect(() => {
    const view = scroller.current!;
    const listen = (event: WheelEvent) => onWheel.current!(event);
    view.addEventListener("wheel", listen, { passive: false });
    return () => view.removeEventListener("wheel", listen);
  }, []);

  // A selection made elsewhere is brought into the window.
  const chosen = from === undefined ? undefined : stars[from];
  useEffect(() => {
    if (!chosen) return;
    const view = scroller.current!;
    const { x, y } = chosen;
    if (x < view.scrollLeft || x > view.scrollLeft + box.width) view.scrollLeft = x - box.width / 2;
    if (y < view.scrollTop || y > view.scrollTop + box.height) view.scrollTop = y - box.height / 2;
  }, [from, box]);

  const point = (event: { clientX: number; clientY: number; currentTarget: Element }): [number, number] => {
    const frame = event.currentTarget.getBoundingClientRect();
    return [event.clientX - frame.left, event.clientY - frame.top];
  };

  function onPointerDown(event: PointerEvent) {
    const view = scroller.current!;
    // A finger scrolls the window by itself.
    if (event.pointerType === "touch" || event.button !== 0) return;
    drag.current = { x: event.clientX, y: event.clientY, left: view.scrollLeft, top: view.scrollTop, moved: false };
  }

  function onPointerMove(event: PointerEvent) {
    const start = drag.current;
    if (start && event.buttons === 1) {
      const [dx, dy] = [event.clientX - start.x, event.clientY - start.y];
      if (!start.moved && Math.hypot(dx, dy) < DRAG) return;
      if (!start.moved) event.currentTarget.setPointerCapture?.(event.pointerId);
      start.moved = true;
      scroller.current!.scrollLeft = start.left - dx;
      scroller.current!.scrollTop = start.top - dy;
      setHover(undefined);
    } else {
      setHover(starNear(stars, ...point(event)));
    }
  }

  const over = hover === undefined ? undefined : stars[hover];
  const used = (index: number) => [
    links.filter((link) => link.target === index).length,
    links.filter((link) => link.source === index).length,
  ];
  const place = over && {
    x: over.x - (scroller.current?.scrollLeft ?? 0),
    y: over.y - (scroller.current?.scrollTop ?? 0),
  };

  return (
    <div className="constellation">
      <Zoom
        tools={tools}
        onOut={zoom > 1 ? () => zoomTo(zoom / STEP) : undefined}
        onIn={zoom < MOST ? () => zoomTo(zoom * STEP) : undefined}
      />
      <div className={zoom > 1 ? "sky-scroll is-large" : "sky-scroll"} ref={scroller}>
        <svg
          className={`sky ${from === undefined ? "" : "has-selection"} ${over ? "is-over" : ""}`}
          width={width}
          height={height}
          role="img"
          aria-label={t.constellationHelp(map.grain)}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerLeave={() => setHover(undefined)}
          onClick={(event) => {
            const wasDrag = drag.current?.moved;
            drag.current = undefined;
            if (wasDrag) return;
            const at = point(event);
            const star = starNear(stars, ...at);
            if (star !== undefined) return onSelectGroup(star);
            const link = linkNear(lit, stars, ...at);
            if (link) onSelect(link.source, link.target);
            else if (selected) onClear();
          }}
        >
          <Rays stars={stars} links={links} lit={lit} />
          {stars.map(({ x, y, r }, i) => (
            <circle
              key={map.groups[i]!.id}
              className={`star ${i === from || i === to ? "is-chosen" : from !== undefined && !near.has(i) ? "is-far" : ""}`}
              cx={x}
              cy={y}
              r={r}
            />
          ))}
          {over && <circle className="star-over" cx={over.x} cy={over.y} r={over.r + 3} />}
          {labels.map(({ index, text, x, y }) => (
            <text key={index} className={`star-name ${index === from || index === to ? "is-chosen" : ""}`} x={x} y={y}>
              {text}
            </text>
          ))}
        </svg>
      </div>
      {place && (
        <div
          className="tooltip"
          role="tooltip"
          style={{
            ...(place.x > box.width / 2 ? { right: box.width - place.x + 16 } : { left: place.x + 16 }),
            ...(place.y > box.height / 2 ? { bottom: box.height - place.y + 16 } : { top: place.y + 16 }),
          }}
        >
          <b>{map.groups[hover!]!.label}</b>
          <span>{t.usage(...(used(hover!) as [number, number]))}</span>
        </div>
      )}
    </div>
  );
}
