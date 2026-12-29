import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { visibleLinks } from "../model";
import { makeMap } from "../testing";
import { GroupList } from "./GroupList";

const map = makeMap(
  ["Shop.Web", "Shop.Sales.Api", "Shop.Sales.Core", "Host"],
  [
    [0, 1, [["references", "EXTRACTED", 3]]],
    [2, 1, [["references", "EXTRACTED", 1]]],
    [3, 1, [["references", "EXTRACTED", 1]]],
  ],
);

function show(chosen: string[] = []) {
  const onSelectGroup = vi.fn();
  render(<GroupList map={map} links={visibleLinks(map, [])} chosen={chosen} onSelectGroup={onSelectGroup} />);
  return onSelectGroup;
}
const names = () => screen.getAllByRole("button", { name: /Shop|Host/ }).map((row) => row.getAttribute("aria-label"));

it("lists every group under what its name starts with, and says how many links run against the order", async () => {
  const onSelectGroup = show();
  expect(names()).toEqual([
    "Host, 1 link against the order",
    "Shop.Sales.Api, 2 links against the order",
    "Shop.Sales.Core, 1 link against the order",
    "Shop.Web",
  ]);
  expect(screen.getByRole("group", { name: "Shop.Sales" })).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: /^Shop\.Sales\.Core/ }));
  expect(onSelectGroup).toHaveBeenCalledWith(2);
});

it("lists the groups by layer", async () => {
  show();
  await userEvent.click(screen.getByRole("button", { name: "By layer" }));
  expect(names().map((name) => name!.split(",")[0])).toEqual(["Shop.Web", "Shop.Sales.Api", "Shop.Sales.Core", "Host"]);
  expect(screen.getByRole("group", { name: "Layer 3" })).toBeTruthy();
});

it("filters by any part of the full name, and Enter takes the first", async () => {
  const onSelectGroup = show();
  await userEvent.type(screen.getByRole("searchbox", { name: "Filter modules" }), "sales.c");
  expect(names()).toEqual(["Shop.Sales.Core, 1 link against the order"]);
  await userEvent.keyboard("{Enter}");
  expect(onSelectGroup).toHaveBeenCalledWith(2);
  await userEvent.type(screen.getByRole("searchbox"), "x");
  expect(screen.getByText('Nothing matches "sales.cx"')).toBeTruthy();
});

it("is one stop for the keyboard, and the arrows walk it", async () => {
  show(["Shop.Sales.Core"]);
  const row = (name: RegExp) => screen.getByRole("button", { name });
  expect(row(/Core/).getAttribute("aria-current")).toBe("true");
  screen.getByRole("button", { name: "By layer" }).focus();
  await userEvent.tab();
  expect(document.activeElement).toBe(row(/Core/));
  await userEvent.keyboard("{ArrowDown}");
  expect(document.activeElement).toBe(row(/Web/));
  await userEvent.keyboard("{Home}");
  expect(document.activeElement).toBe(row(/Host/));
  await userEvent.click(screen.getByRole("searchbox"));
  await userEvent.keyboard("{ArrowDown}");
  expect(document.activeElement).toBe(row(/Host/));
});

it("keeps Enter to itself, so that it does not also press a button of the panel it opens", () => {
  show();
  expect(fireEvent.keyDown(screen.getByRole("searchbox"), { key: "Enter" })).toBe(false);
});
