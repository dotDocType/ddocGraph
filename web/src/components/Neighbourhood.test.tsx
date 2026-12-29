import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { visibleLinks } from "../model";
import { makeMap } from "../testing";
import { Neighbourhood } from "./Neighbourhood";

const ids = Array.from({ length: 14 }, (_, i) => `Module${i}`);
const map = makeMap(ids, [
  ...Array.from({ length: 12 }, (_, i): [number, number, [["references", "EXTRACTED", number]]] => [
    i,
    12,
    [["references", "EXTRACTED", i + 1]],
  ]),
  [12, 13, [["references", "EXTRACTED", 4]]],
  [12, 3, [["references", "EXTRACTED", 1]]],
]);

const names = () => screen.getAllByRole("button", { name: /^Module/ });

it("goes to a neighbour from its name, and to the link from its count", async () => {
  const onSelect = vi.fn();
  const onSelectGroup = vi.fn();
  render(
    <Neighbourhood map={map} links={visibleLinks(map, [])} index={12} onSelect={onSelect} onSelectGroup={onSelectGroup} />,
  );
  await userEvent.click(screen.getByRole("button", { name: "Module11" }));
  expect(onSelectGroup).toHaveBeenCalledWith(11);
  expect(onSelect).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "12 edges, Module11 uses Module12" }));
  expect(onSelect).toHaveBeenCalledWith(11, 12);
});

it("shows at most five groups per side until all are asked for", async () => {
  render(
    <Neighbourhood map={map} links={visibleLinks(map, [])} index={12} onSelect={vi.fn()} onSelectGroup={vi.fn()} />,
  );
  expect(names()).toHaveLength(7);
  await userEvent.click(screen.getByRole("button", { name: "Show all 14 links" }));
  expect(names()).toHaveLength(14);
  expect(screen.getByRole("heading", { name: "Used by (12)" })).toBeTruthy();
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Show fewer" }));
  await userEvent.keyboard("{Enter}");
  expect(names()).toHaveLength(7);
});

it("says in text and in colour that a link is against the order", () => {
  const { container } = render(
    <Neighbourhood map={map} links={visibleLinks(map, [])} index={12} onSelect={vi.fn()} onSelectGroup={vi.fn()} />,
  );
  expect(screen.getByRole("button", { name: "1 edge, against the order, Module12 uses Module3" })).toBeTruthy();
  expect(container.querySelectorAll("path.is-against")).toHaveLength(1);
  expect(container.querySelector(".hub")!.textContent).toBe("Module12"); // the curves meet at a named node
});

it("shows the last part of a folder in the narrow drawing, and the whole path when all are listed", async () => {
  const many = Array.from({ length: 6 }, (_, i): [number, number, [["references", "EXTRACTED", 1]]] => [
    i,
    6,
    [["references", "EXTRACTED", 1]],
  ]);
  const paths = Array.from({ length: 7 }, (_, i) => `src/pages/App/Part${i}`);
  const folders = makeMap(paths, many, { grain: "folder" });
  render(
    <Neighbourhood map={folders} links={visibleLinks(folders, [])} index={6} onSelect={vi.fn()} onSelectGroup={vi.fn()} />,
  );
  expect(screen.getByRole("button", { name: "src/pages/App/Part0" }).textContent).toBe("Part0");
  await userEvent.click(screen.getByRole("button", { name: "Show all 6 links" }));
  expect(screen.getByRole("button", { name: "src/pages/App/Part0" }).textContent).toBe("src/pages/App/Part0");
});
