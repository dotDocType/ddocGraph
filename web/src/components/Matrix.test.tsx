import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { visibleLinks } from "../model";
import { makeMap } from "../testing";
import { Matrix } from "./Matrix";

const map = makeMap(
  ["Shop.Host", "Billing.Core", "Orders.Web"],
  [
    [0, 1, [["references", "EXTRACTED", 1]]],
    [0, 2, [["references", "EXTRACTED", 3]]],
    [2, 1, [["references", "EXTRACTED", 12]]],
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
  const view = render(<Matrix map={map} links={visibleLinks(map, [])} selected={selected} {...calls} />);
  return { ...calls, ...view, grid: screen.getByRole("application") };
}

// Three groups: the cell has its largest size, 96 px.
const at = (row: number, column: number) => ({ clientX: column * 96 + 5, clientY: row * 96 + 5 });

it("selects the mark that is clicked, with the row as the user", () => {
  const { grid, onSelect } = show();
  fireEvent.click(grid, at(2, 1));
  expect(onSelect).toHaveBeenCalledExactlyOnceWith(2, 1);
});

it("ignores a click on an empty cell when nothing is selected", () => {
  const { grid, onSelect, onSelectGroup, onClear } = show();
  fireEvent.click(grid, at(1, 0));
  for (const call of [onSelect, onSelectGroup, onClear]) expect(call).not.toHaveBeenCalled();
});

it("walks the marks with the arrows, opens with Enter and clears with Escape", async () => {
  const { grid, onSelect, onClear } = show();
  const user = userEvent.setup();
  grid.focus();
  await user.keyboard("{ArrowRight}{ArrowRight}{Enter}");
  expect(onSelect).toHaveBeenCalledExactlyOnceWith(0, 2);
  await user.keyboard("{ArrowLeft}{ArrowDown}");
  expect(screen.getByRole("status").textContent).toBe(
    "Orders.Web uses Billing.Core, 12 edges, against the computed order",
  );
  await user.keyboard("{Escape}");
  expect(onClear).toHaveBeenCalledOnce();
});

it("starts from the selected mark", async () => {
  const { grid, onSelect } = show([2, 1]);
  grid.focus();
  await userEvent.keyboard("{ArrowUp}{Enter}");
  expect(onSelect).toHaveBeenCalledWith(0, 1);
});

it("tells the names and the count under the pointer", () => {
  const { grid } = show();
  fireEvent.pointerMove(grid, at(0, 1));
  expect(screen.getByRole("tooltip").textContent).toBe("Shop.HostusesBilling.Core1 edge");
  fireEvent.pointerMove(grid, at(1, 0));
  expect(screen.queryByRole("tooltip")).toBeNull();
});

it("selects a group from its name", () => {
  const { onSelectGroup } = show();
  fireEvent.click(screen.getByTitle("Billing.Core"), { clientY: 101 });
  expect(onSelectGroup).toHaveBeenCalledWith(1);
});

it("draws one path per colour, not one element per mark", () => {
  const { container } = show([2, 1]);
  expect(container.querySelectorAll("path.mark").length).toBeLessThanOrEqual(4);
  expect(container.querySelector("path.mark-against.is-lit")).toBeTruthy();
});

it("clears the selection with a click on an empty cell", () => {
  const { grid, onClear } = show([2, 1]);
  fireEvent.click(grid, at(1, 0));
  expect(onClear).toHaveBeenCalledOnce();
});

it("names the group beside a small cell before it is clicked", () => {
  const ids = Array.from({ length: 100 }, (_, i) => `Module${i}`);
  const large = makeMap(ids, [[0, 1, [["references", "EXTRACTED", 1]]]]);
  const onSelectGroup = vi.fn();
  const { container } = render(
    <Matrix map={large} links={visibleLinks(large, [])} selected={undefined} onSelect={vi.fn()} onSelectGroup={onSelectGroup} onClear={vi.fn()} />,
  );
  const side = container.querySelector(".matrix-side")!; // 584 px for 100 rows
  fireEvent.pointerMove(side, { clientX: 5, clientY: 5.84 * 42 + 1 });
  expect(screen.getByRole("tooltip").textContent).toBe("Module42");
  fireEvent.click(side, { clientX: 5, clientY: 5.84 * 42 + 1 });
  expect(onSelectGroup).toHaveBeenCalledWith(42);
  fireEvent.pointerLeave(side);
  expect(screen.queryByRole("tooltip")).toBeNull();
});

it("names the selected row while the cells are too small for names", () => {
  const ids = Array.from({ length: 80 }, (_, i) => `Shop.Part${i}`);
  const large = makeMap(ids, [[0, 40, [["references", "EXTRACTED", 1]]]]);
  const props = { map: large, links: visibleLinks(large, []), onSelect: vi.fn(), onSelectGroup: vi.fn(), onClear: vi.fn() };
  const { container, rerender } = render(<Matrix {...props} selected={undefined} />);
  expect(container.querySelector(".matrix-here")).toBeNull();
  rerender(<Matrix {...props} selected={[40, 40]} />);
  expect(container.querySelector(".matrix-here")!.textContent).toBe("Shop.Part40");
});

it("keeps Enter to itself, so that it does not also press a button of the panel it opens", () => {
  const { grid } = show();
  fireEvent.keyDown(grid, { key: "ArrowDown" });
  expect(fireEvent.keyDown(grid, { key: "Enter" })).toBe(false);
});
