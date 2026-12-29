import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { visibleLinks } from "../model";
import { makeMap } from "../testing";
import { GroupPanel } from "./GroupPanel";
import { ImpactList } from "./ImpactList";
import { LinkPanel } from "./LinkPanel";

const map = makeMap(
  ["Orders.Web", "Billing.Core"],
  [
    [0, 1, [["references", "EXTRACTED", 60], ["messages", "INFERRED", 3]]],
    [1, 0, [["references", "EXTRACTED", 2]]],
  ],
  { cycles: [2] },
);
map.groups.forEach((group) => (group.cycle = 0));
map.groups[1]!.files = 1200;
const links = visibleLinks(map, []);
const view = { grain: "module", tests: "0" };

let answers: Record<string, unknown>;
let asked: URL[];
beforeEach(() => {
  asked = [];
  vi.stubGlobal("fetch", async (input: string) => {
    const url = new URL(input, location.origin);
    asked.push(url);
    const offset = url.searchParams.get("offset");
    return Response.json(answers[offset && offset !== "0" ? `${url.pathname}@${offset}` : url.pathname]);
  });
});
afterEach(() => vi.unstubAllGlobals());

const edge = (source: string, line: number | null, family = "references") => ({
  source,
  target: "b/Draft.cs",
  family,
  kind: "roslyn_ref",
  tier: "EXTRACTED",
  confidence: 1,
  line,
  label: "",
});

function showLink(off: string[] = []) {
  const calls = { onOpenFiles: vi.fn(), onSelectGroup: vi.fn() };
  render(<LinkPanel map={map} view={view} source={0} target={1} off={off} {...calls} />);
  return calls;
}

it("LinkPanel says who uses whom, how much and how sure it is", async () => {
  answers = { "/api/link": { total: 63, next_offset: null, edges: [edge("a/Closer.cs", 214), edge("a/Page.js", null)] } };
  const { onOpenFiles, onSelectGroup } = showLink();
  expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Orders.Web uses Billing.Core");
  expect(screen.getByText("63 edges between files: 60 extracted, 3 inferred")).toBeTruthy();
  expect(await screen.findByText("line 214, references")).toBeTruthy();
  expect(screen.getByText("line not recorded, references")).toBeTruthy();
  expect(screen.getByText(/Extracted: resolved by the compiler, or read from a project file or a table mapping/)).toBeTruthy();
  expect(screen.getByText(/Inferred: /)).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "See these files" }));
  expect(onOpenFiles).toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Billing.Core" }));
  expect(onSelectGroup).toHaveBeenCalledWith(1);
});

it("LinkPanel gives each file once, with its targets and every reason together", async () => {
  const edges = [
    edge("a/Closer.cs", 11),
    { ...edge("a/Closer.cs", 11, "injection"), kind: "roslyn_di" },
    { ...edge("a/Closer.cs", 62), target: "b/State.cs" },
    edge("a/Page.cs", 7),
  ];
  answers = { "/api/link": { total: 4, next_offset: null, edges } };
  showLink();
  await screen.findByText("line 11, references and injection");
  expect(screen.getAllByTitle("a/Closer.cs")).toHaveLength(1);
  expect(screen.getAllByTitle("b/Draft.cs")).toHaveLength(2); // once per file that uses it
  expect(screen.getByText("line 62, references")).toBeTruthy();
});

it("LinkPanel says against the order after the names, not above them", () => {
  answers = { "/api/link": { total: 0, next_offset: null, edges: [] } };
  render(<LinkPanel map={map} view={view} source={1} target={0} off={[]} onOpenFiles={vi.fn()} onSelectGroup={vi.fn()} />);
  const heading = screen.getByRole("heading", { level: 2 });
  expect(heading.compareDocumentPosition(screen.getByText("Against the order"))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
});

it("LinkPanel asks for the next page", async () => {
  answers = {
    "/api/link": { total: 201, next_offset: 200, edges: [edge("a/1.cs", 1)] },
    "/api/link@200": { total: 201, next_offset: null, edges: [edge("a/2.cs", 2)] },
  };
  showLink();
  await userEvent.click(await screen.findByRole("button", { name: "Show more" }));
  expect(await screen.findByTitle("a/2.cs")).toBeTruthy();
  expect(screen.getByTitle("a/1.cs")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  expect(asked.at(-1)!.searchParams.get("offset")).toBe("200");
});

it("LinkPanel follows the filters", async () => {
  answers = { "/api/link": { total: 60, next_offset: null, edges: [edge("a/1.cs", 1)] } };
  showLink(["messages"]);
  expect(screen.getByText("60 edges between files, all extracted")).toBeTruthy();
  expect(await screen.findByTitle("a/1.cs")).toBeTruthy();
  expect(asked.at(-1)!.searchParams.getAll("off")).toEqual(["messages"]); // the server filters, then makes pages
});

const FILES = {
  "/api/group": {
    total: 2,
    files: [
      { path: "b/Draft.cs", type: "code_file", used_by: 31, uses: 2 },
      { path: "b/Módulo & Nota #1.cs", type: "code_file", used_by: 1, uses: 0 },
    ],
  },
  "/api/impact": { path: "b/Draft.cs", depth: 2, total: 0, groups: [], files: [] },
};

function showGroup(more: { map?: typeof map; file?: string } = {}) {
  const calls = { onOpenFiles: vi.fn(), onSelectLink: vi.fn(), onSelectGroup: vi.fn() };
  render(<GroupPanel map={more.map ?? map} view={view} index={1} links={links} file={more.file} {...calls} />);
  return calls;
}

it("GroupPanel gives the facts, the files by use and the way to the files", async () => {
  answers = FILES;
  const { onOpenFiles } = showGroup();
  expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Billing.Core");
  expect(screen.getByText("1,200 files in layer 0, inside a cycle of 2 modules")).toBeTruthy();
  const files = await screen.findAllByRole("button", { name: /\.cs/ });
  expect(files.map((f) => f.textContent)).toEqual([
    expect.stringContaining("used by 31"),
    expect.stringContaining("used by 1"),
  ]);
  await userEvent.click(screen.getByRole("button", { name: "Open files" }));
  expect(onOpenFiles).toHaveBeenCalled();
});

it("GroupPanel asks for the impact of one file, whatever its name", async () => {
  answers = FILES;
  showGroup();
  await userEvent.click(await screen.findByRole("button", { name: /Nota #1/ }));
  await userEvent.click(screen.getByRole("button", { name: "Show what a change here affects" }));
  await screen.findByText("Nothing else is linked to this file within two steps");
  expect(asked.at(-1)!.searchParams.get("path")).toBe("b/Módulo & Nota #1.cs");
});

it("GroupPanel opens the file that was searched, and the only file of a file group", async () => {
  answers = FILES;
  showGroup({ file: "b/Draft.cs" });
  expect(await screen.findByRole("button", { name: "Show what a change here affects" })).toBeTruthy();
});

it("GroupPanel brings the searched file into view", async () => {
  answers = FILES;
  const shown: (string | null)[] = [];
  Element.prototype.scrollIntoView = function () {
    shown.push(this.textContent);
  };
  showGroup({ file: "b/Módulo & Nota #1.cs" });
  await screen.findByRole("button", { name: "Show what a change here affects" });
  expect(shown).toEqual([expect.stringContaining("Nota #1.cs")]);
});

it("GroupPanel starts with twenty files, and shows the searched one wherever it stands", async () => {
  const many = Array.from({ length: 30 }, (_, i) => ({ path: `b/F${i}.cs`, type: "code_file", used_by: 30 - i, uses: 0 }));
  answers = { ...FILES, "/api/group": { total: 30, files: many } };
  const { unmount } = render(
    <GroupPanel map={map} view={view} index={1} links={links} file={undefined} onOpenFiles={vi.fn()} onSelectLink={vi.fn()} onSelectGroup={vi.fn()} />,
  );
  const all = await screen.findByRole("button", { name: "Show all 30 files" });
  expect(screen.getAllByRole("button", { name: /F\d+\.cs/ })).toHaveLength(20);
  await userEvent.click(all);
  expect(screen.getAllByRole("button", { name: /F\d+\.cs/ })).toHaveLength(30);
  unmount();
  showGroup({ file: "b/F27.cs" });
  expect(await screen.findByRole("button", { name: /F27\.cs/ })).toBeTruthy();
});

it("GroupPanel offers no way to files at file grain", async () => {
  answers = { ...FILES, "/api/group": { total: 1, files: [FILES["/api/group"].files[0]] } };
  showGroup({ map: { ...map, grain: "file" } });
  expect(await screen.findByRole("button", { name: "Show what a change here affects" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Open files" })).toBeNull();
});

it("ImpactList lists what must and should change, and counts the rest per group", async () => {
  answers = {
    "/api/impact": {
      path: "b/Draft.cs",
      depth: 2,
      total: 16,
      groups: [
        { id: "Orders.Web", must: 1, should: 1, may: 12 },
        { id: "", must: 0, should: 0, may: 2 },
      ],
      files: [
        { path: "a/Closer.cs", group: "Orders.Web", impact: "MUST_UPDATE", distance: 1 },
        { path: "a/Page.cs", group: "Orders.Web", impact: "SHOULD_CHECK", distance: 1 },
      ],
    },
  };
  render(<ImpactList map={map} view={view} path="b/Draft.cs" />);
  expect(asked).toHaveLength(0);
  await userEvent.click(screen.getByRole("button", { name: "Show what a change here affects" }));
  expect(await screen.findByText("Must change with it (1)")).toBeTruthy();
  expect(screen.getByText("Should be checked (1)")).toBeTruthy();
  expect(screen.getByTitle("a/Closer.cs")).toBeTruthy();
  const may = screen.getByText("May be affected (14)").parentElement!;
  expect(may.textContent).toContain("Orders.Web12");
  expect(may.textContent).toContain("Outside this map2");
});

it("shows the message of a failed request", async () => {
  vi.stubGlobal("fetch", async () =>
    Response.json({ error: { code: "not_found", message: "'x' is not on the map" } }, { status: 404 }),
  );
  showLink();
  await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("'x' is not on the map"));
});
