import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import type { MapData } from "../api";
import { visibleLinks } from "../model";
import { makeMap } from "../testing";
import type { ScreenState } from "../url";
import { Rail } from "./Rail";

const map = makeMap(["web", "app"], [[0, 1, [["references", "EXTRACTED", 1200], ["messages", "INFERRED", 7]]]], {
  hidden: { test_file: 31 },
});
const STATE: ScreenState = { scope: [], tests: false, off: [] };

function show(given: { map?: MapData; state?: Partial<ScreenState>; canOpenFiles?: boolean }) {
  const calls = { onGrain: vi.fn(), onToggle: vi.fn(), onTests: vi.fn(), onSelectGroup: vi.fn() };
  render(
    <Rail
      map={given.map ?? map}
      state={{ ...STATE, ...given.state }}
      links={visibleLinks(given.map ?? map, [])}
      chosen={[]}
      canOpenFiles={given.canOpenFiles ?? false}
      {...calls}
    />,
  );
  return calls;
}

it("shows the total of a filter even when it is off", async () => {
  const { onToggle } = show({ state: { off: ["references"] } });
  const box = screen.getByRole<HTMLInputElement>("checkbox", { name: /References/ });
  expect(box.checked).toBe(false);
  expect(box.closest("label")!.textContent).toContain("1,200");
  await userEvent.click(screen.getByRole("checkbox", { name: /Inferred/ }));
  expect(onToggle).toHaveBeenCalledWith("INFERRED");
});

it("disables Module in a repository with one module and says why", () => {
  show({ map: { ...map, grain: "folder", grains: ["folder"], single_module: true } });
  const button = screen.getByRole<HTMLButtonElement>("button", { name: "Module" });
  expect(button.disabled).toBe(true);
  expect(screen.getByText("This repository has a single module")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Folder" }).getAttribute("aria-pressed")).toBe("true");
});

it("disables File until something is selected", () => {
  show({});
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "File" }).disabled).toBe(true);
  expect(screen.getByText("Select a module first")).toBeTruthy();
});

it("names what to select at folder grain", () => {
  show({ map: { ...map, grain: "folder" }, state: { grain: "folder" } });
  expect(screen.getByText("Select a folder first")).toBeTruthy();
});

it("opens files once something is selected", async () => {
  const { onGrain } = show({ canOpenFiles: true });
  await userEvent.click(screen.getByRole("button", { name: "File" }));
  expect(onGrain).toHaveBeenCalledWith("file");
  expect(screen.queryByText("Select a module first")).toBeNull();
});

it("offers the tests with their number", async () => {
  const { onTests } = show({});
  const box = screen.getByRole("checkbox", { name: /Include tests/ });
  expect(box.closest("label")!.textContent).toContain("31");
  await userEvent.click(box);
  expect(onTests).toHaveBeenCalledWith(true);
});

it("says in plain words what the kinds of evidence are", () => {
  show({});
  expect(screen.getByText(/Extracted: resolved by the compiler, or read from a project file or a table mapping/).textContent).toContain("Inferred: ");
});

it("folds the filters below the list, and says how many are changed", () => {
  show({ state: { off: ["messages"], tests: true } });
  const filters = screen.getByText("Filters").closest("details")!;
  expect(filters.open).toBe(false);
  expect(filters.querySelector("summary")!.textContent).toContain("2 changed");
  expect(filters.contains(screen.getByRole("checkbox", { name: /Messages/ }))).toBe(true);
  expect(filters.contains(screen.getByRole("searchbox"))).toBe(false);
});

it("keeps the list in its place when something gets selected", () => {
  show({});
  const notes = () => document.querySelectorAll(".rail > section:first-child .note").length;
  const before = notes();
  cleanup();
  show({ canOpenFiles: true });
  expect(notes()).toBe(before);
});
