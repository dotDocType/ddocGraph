import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { visibleLinks } from "../model";
import { makeMap } from "../testing";
import { LinkTable } from "./LinkTable";

const map = makeMap(
  ["web", "app", "core"],
  [
    [0, 1, [["references", "EXTRACTED", 5]]],
    [1, 2, [["references", "EXTRACTED", 9]]],
    [2, 0, [["references", "EXTRACTED", 1]]],
    [2, 1, [["references", "EXTRACTED", 2]]],
  ],
);

function show(selected?: [string, string]) {
  const onSelect = vi.fn();
  render(<LinkTable map={map} links={visibleLinks(map, [])} selected={selected} onSelect={onSelect} />);
  return onSelect;
}

const rows = () =>
  screen
    .getAllByRole("row")
    .slice(1)
    .map((row) => within(row).getAllByRole("gridcell").map((cell) => cell.textContent));

it("starts with the links against the order, then the heaviest", () => {
  show();
  expect(rows()).toEqual([
    ["core", "app", "2", "Against"],
    ["core", "web", "1", "Against"],
    ["app", "core", "9", "Follows"],
    ["web", "app", "5", "Follows"],
  ]);
  expect(screen.getByRole("columnheader", { name: "Order" }).getAttribute("aria-sort")).toBe("descending");
});

it("sorts by a clicked header and says so", async () => {
  show();
  const user = userEvent.setup();
  const edges = screen.getByRole("columnheader", { name: "Edges" });
  await user.click(within(edges).getByRole("button"));
  expect(rows().map((r) => r[2])).toEqual(["9", "5", "2", "1"]);
  expect(edges.getAttribute("aria-sort")).toBe("descending");
  expect(screen.getByRole("columnheader", { name: "Order" }).getAttribute("aria-sort")).toBe("none");
  await user.click(within(edges).getByRole("button"));
  expect(rows().map((r) => r[2])).toEqual(["1", "2", "5", "9"]);
  expect(edges.getAttribute("aria-sort")).toBe("ascending");
  await user.click(within(screen.getByRole("columnheader", { name: "Uses" })).getByRole("button"));
  expect(rows().map((r) => r[0])).toEqual(["app", "core", "core", "web"]);
});

it("selects with a click, and with the arrows and Enter", async () => {
  const onSelect = show();
  const user = userEvent.setup();
  await user.click(screen.getAllByRole("row")[1]!);
  expect(onSelect).toHaveBeenLastCalledWith(2, 1);
  await user.keyboard("{ArrowDown}{ArrowDown}{Enter}");
  expect(onSelect).toHaveBeenLastCalledWith(1, 2);
  await user.keyboard("{End}{Enter}");
  expect(onSelect).toHaveBeenLastCalledWith(0, 1);
  await user.keyboard("{Home}{ArrowUp}{Enter}");
  expect(onSelect).toHaveBeenLastCalledWith(2, 1);
});

it("has one tab stop in the rows and marks the selected one", () => {
  show(["app", "core"]);
  const stops = screen.getAllByRole("row").filter((row) => row.tabIndex === 0);
  expect(stops).toHaveLength(1);
  expect(stops[0]!.getAttribute("aria-selected")).toBe("true");
  expect(stops[0]!.textContent).toContain("app");
});

it("keeps Enter to itself, so that it does not also press a button of the panel it opens", () => {
  show();
  expect(fireEvent.keyDown(screen.getAllByRole("row")[1]!, { key: "Enter" })).toBe(false);
});
