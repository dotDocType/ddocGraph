import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { visibleLinks } from "../model";
import { makeMap } from "../testing";
import { Constellation } from "./Constellation";

const map = makeMap(
  ["Shop.Host", "Orders.Web", "Billing.Core", "Lonely"],
  [
    [0, 1, [["references", "EXTRACTED", 3]]],
    [1, 2, [["references", "EXTRACTED", 12]]],
    [2, 0, [["references", "EXTRACTED", 1]]],
  ],
);

beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      callback: ResizeObserverCallback;
      constructor(callback: ResizeObserverCallback) {
        this.callback = callback;
      }
      observe() {
        const contentRect = { width: 900, height: 600 } as DOMRectReadOnly;
        this.callback([{ contentRect } as ResizeObserverEntry], this as unknown as ResizeObserver);
      }
      disconnect() {}
    },
  );
});
afterEach(() => vi.unstubAllGlobals());

function show(selected?: [number, number]) {
  const calls = { onSelect: vi.fn(), onSelectGroup: vi.fn(), onClear: vi.fn() };
  const view = render(
    <Constellation map={map} links={visibleLinks(map, [])} selected={selected} hasWheel {...calls} />,
  );
  const sky = screen.getByRole("img", { name: /^Constellation/ });
  const stars = [...view.container.querySelectorAll("circle.star")];
  const place = (i: number) => ({ clientX: Number(stars[i]!.getAttribute("cx")), clientY: Number(stars[i]!.getAttribute("cy")) });
  return { ...calls, ...view, sky, stars, place };
}
const names = (container: HTMLElement) => [...container.querySelectorAll(".star-name")].map((name) => name.textContent);

it("draws a star per group with its name, and one path per colour of link", () => {
  const { container, stars } = show();
  expect(stars).toHaveLength(4);
  expect(names(container).sort()).toEqual(["Billing.Core", "Lonely", "Orders.Web", "Shop.Host"]);
  expect(container.querySelectorAll("path.ray")).toHaveLength(2);
  expect(container.querySelectorAll("path.ray.is-against")).toHaveLength(1);
});

it("selects the star that is clicked, and clears with a click on nothing", () => {
  const { sky, place, onSelectGroup, onClear } = show([1, 1]);
  fireEvent.click(sky, place(2));
  expect(onSelectGroup).toHaveBeenCalledWith(2);
  fireEvent.click(sky, { clientX: 1, clientY: 1 });
  expect(onClear).toHaveBeenCalled();
});

it("lights the links of the selected star with their direction, and names only its neighbours", () => {
  const { container } = show([0, 0]);
  expect(container.querySelectorAll("path.ray.is-lit")).toHaveLength(2); // one follows the order, one is against it
  expect(container.querySelectorAll("path.arrow")).toHaveLength(2);
  expect(names(container)).not.toContain("Lonely");
  expect(container.querySelectorAll("circle.star.is-far")).toHaveLength(1);
});

it("opens a lit link that is clicked, and only a lit one", () => {
  const middle = (a: { clientX: number; clientY: number }, b: typeof a) => ({
    clientX: (a.clientX + b.clientX) / 2,
    clientY: (a.clientY + b.clientY) / 2,
  });
  const { sky, place, onSelect, unmount } = show([0, 0]);
  fireEvent.click(sky, middle(place(0), place(1)));
  expect(onSelect).toHaveBeenCalledWith(0, 1);
  unmount();
  const rest = show();
  fireEvent.click(rest.sky, middle(rest.place(0), rest.place(1)));
  expect(rest.onSelect).not.toHaveBeenCalled();
});

it("lights one link when a link is selected", () => {
  const { container } = show([1, 2]);
  expect(container.querySelectorAll("path.arrow")).toHaveLength(1);
  expect(names(container).sort()).toEqual(["Billing.Core", "Orders.Web"]);
});

it("tells the full name and the use of the star under the pointer", () => {
  const { sky, place } = show();
  fireEvent.pointerMove(sky, place(1));
  expect(screen.getByRole("tooltip").textContent).toBe("Orders.Webused by 1, uses 1");
});

it("zooms with the buttons and the wheel, between the whole and a limit", async () => {
  const { sky, container } = show();
  const width = () => Number(container.querySelector("svg.sky")!.getAttribute("width"));
  expect(width()).toBe(900);
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Zoom out" }).disabled).toBe(true);
  await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
  expect(width()).toBeGreaterThan(900);
  const before = width();
  expect(fireEvent.wheel(sky, { deltaY: -100 })).toBe(false); // the page does not scroll too
  expect(width()).toBeGreaterThan(before);
  for (let i = 0; i < 40; i++) fireEvent.wheel(sky, { deltaY: 400 });
  expect(width()).toBe(900);
});
