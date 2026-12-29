import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { LanguageProvider } from "./language";
import { makeMap } from "./testing";

const modules = makeMap(
  ["web", "app", "Módulo A & B #1"],
  [
    [0, 1, [["references", "EXTRACTED", 5]]],
    [1, 2, [["messages", "INFERRED", 4]]],
    [2, 1, [["references", "EXTRACTED", 1]]],
  ],
  { cycles: [2] },
);
const files = makeMap(["w.cs", "a.cs"], [[0, 1, [["references", "EXTRACTED", 5]]]], { grain: "file" });
const FRESH = { is_stale: false, config_changed: false, added: 0, removed: 0, changed: 0 };
const status = { project: "sample-shop", build_id: "b1", built_at: "2026-01-02T03:04:05+00:00", build_command: "build it" };

let asked: URL[];
let refuse: { status: number; error: object } | undefined;
let answers: Record<string, () => Response | Promise<Response>>; // these come before the usual answers

beforeEach(() => {
  asked = [];
  refuse = undefined;
  answers = {
    "/api/freshness": () => Response.json(FRESH),
    "/api/link": () => Response.json({ total: 0, next_offset: null, edges: [] }),
    "/api/group": () => Response.json({ total: 0, files: [] }),
  };
  // jsdom has no modal dialogs; as in a browser, closing one gives the focus back.
  let before: Element | null = null;
  HTMLDialogElement.prototype.showModal = function () {
    before = document.activeElement;
    this.open = true;
    this.querySelector("button")?.focus();
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
    (before as HTMLElement | null)?.focus();
    this.dispatchEvent(new Event("close"));
  };
  history.replaceState(null, "", "/");
  wideWindow(false);
  vi.stubGlobal("fetch", async (input: string) => {
    const url = new URL(input, location.origin);
    asked.push(url);
    const answer = answers[url.pathname];
    if (answer) return answer();
    if (url.pathname === "/api/status") return Response.json(status);
    if (refuse) return Response.json({ error: refuse.error }, { status: refuse.status });
    return Response.json(url.searchParams.get("grain") === "file" ? files : modules);
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const mapRequests = () => asked.filter((url) => url.pathname === "/api/map");
const row = (name: RegExp) => screen.findByRole("row", { name });

it("states the finding and names the project", async () => {
  render(<App />);
  expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe(
    "1 of 3 links runs against the computed order",
  );
  expect(await screen.findByText("sample-shop")).toBeTruthy();
});

it("filters in the browser and keeps the filter in the URL", async () => {
  render(<App />);
  await userEvent.click(await screen.findByRole("checkbox", { name: /Messages/ }));
  expect(screen.getAllByRole("row")).toHaveLength(3);
  expect(screen.getByText(/4 edges hidden by the filters/)).toBeTruthy();
  expect(location.search).toBe("?off=messages");
  expect(mapRequests()).toHaveLength(1);
});

it("opens the files of a selected link, and Back returns", async () => {
  render(<App />);
  await userEvent.click(await row(/^web app/));
  expect(new URLSearchParams(location.search).getAll("link")).toEqual(["web", "app"]);
  await userEvent.click(screen.getByRole("button", { name: "See these files" }));
  await row(/^w\.cs a\.cs/);
  const last = mapRequests().at(-1)!.searchParams;
  expect([last.get("grain"), last.get("within"), last.getAll("scope")]).toEqual(["file", "module", ["web", "app"]]);
  expect(screen.getByText(/Files that link web and app/)).toBeTruthy();
  history.back();
  await row(/^web app/);
  expect(screen.getByRole("button", { name: "Module" }).getAttribute("aria-pressed")).toBe("true");
});

it("opens a shared address with odd characters", async () => {
  history.replaceState(null, "", `/?${new URLSearchParams([["link", "app"], ["link", "Módulo A & B #1"]])}`);
  render(<App />);
  const selected = (await screen.findAllByRole("row")).filter((r) => r.getAttribute("aria-selected") === "true");
  expect(selected.map((r) => within(r).getAllByRole("gridcell")[1]!.textContent)).toEqual(["Módulo A & B #1"]);
});

it.each([
  ["no_graph", "No graph has been built for shop yet."],
  ["unreadable", "schema 1 is old"],
])("shows the message and the build command: %s", async (code, message) => {
  refuse = { status: 503, error: { code, message: "schema 1 is old", build_command: "build it", project: "shop" } };
  const writeText = vi.fn(async () => undefined);
  render(<App />);
  expect(await screen.findByText(message)).toBeTruthy();
  expect(screen.getByText("build it")).toBeTruthy();
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  await act(async () => screen.getByRole("button", { name: "Copy" }).click());
  expect(writeText).toHaveBeenCalledWith("build it");
  expect(screen.getByRole("button", { name: "Copied" })).toBeTruthy();
  refuse = undefined;
  await act(async () => screen.getByRole("button", { name: "Try again" }).click());
  await row(/^web app/);
});

it("offers the previous grain when a selection of files is refused", async () => {
  history.replaceState(null, "", "/?grain=file&within=module&scope=web");
  refuse = { status: 400, error: { code: "too_many_files", message: "Too many.", files: 1001, limit: 1000 } };
  render(<App />);
  expect(await screen.findByText(/^The selection has 1,001 files and the map shows at most 1,000/)).toBeTruthy();
  refuse = undefined;
  await act(async () => screen.getByRole("button", { name: "Back to modules" }).click());
  await row(/^web app/);
  expect(location.search).toBe("?grain=module&group=web");
});

it("shows the shape of the matrix while it loads", async () => {
  answers["/api/map"] = () => new Promise(() => undefined);
  const { container } = render(<App />);
  expect(container.querySelector(".skeleton")).toBeTruthy();
  expect(screen.getByText("Reading the graph")).toBeTruthy();
});

it("states that there are no links, and that there is no cycle", async () => {
  answers["/api/map"] = () => Response.json(makeMap(["a", "b"], []));
  const { unmount } = render(<App />);
  expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe("No dependencies between these modules");
  unmount();
  answers["/api/map"] = () => Response.json(files);
  render(<App />);
  expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe(
    "No cycles. The only link follows the computed order",
  );
});

it("offers everything back when the filters hide all links", async () => {
  history.replaceState(null, "", "/?off=EXTRACTED&off=INFERRED");
  render(<App />);
  expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe("All 3 links are hidden by the filters");
  await userEvent.click(screen.getByRole("button", { name: "Show all" }));
  expect(screen.getAllByRole("row")).toHaveLength(4);
  expect(location.search).toBe("");
});

it("keeps the map usable while freshness is checked, and when that fails", async () => {
  answers["/api/freshness"] = () => new Promise(() => undefined);
  const { unmount } = render(<App />);
  await row(/^web app/);
  expect(await screen.findByText("Checking for changes")).toBeTruthy();
  unmount();

  answers["/api/freshness"] = () => new Response("oops", { status: 500 });
  render(<App />);
  await row(/^web app/);
  expect(await screen.findByText("Could not check for changes")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
  answers["/api/freshness"] = () => Response.json({ ...FRESH, is_stale: true, config_changed: true, changed: 3 });
  await userEvent.click(screen.getByRole("button", { name: "Check again" }));
  expect(await screen.findByText("configuration changed; 3 files changed")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Copy build command" }).title).toBe("build it");
});

it("offers to reload after a rebuild, and says which selection is gone", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  history.replaceState(null, "", "/?group=web");
  render(<App />);
  await row(/^web app/);
  expect(screen.queryByText("The graph was rebuilt")).toBeNull();

  const smaller = makeMap(["app", "core"], [[0, 1, [["references", "EXTRACTED", 1]]]], { build_id: "b2" });
  answers["/api/status"] = () => Response.json({ ...status, build_id: "b2" });
  answers["/api/map"] = () => Response.json(smaller);
  await act(() => vi.advanceTimersByTimeAsync(30_000));
  expect(screen.getByText("The graph was rebuilt")).toBeTruthy();
  expect(screen.getByRole("row", { name: /^web app/ })).toBeTruthy(); // nothing changes by itself

  await act(async () => screen.getByRole("button", { name: "Reload" }).click());
  await row(/^app core/);
  expect(screen.queryByText("The graph was rebuilt")).toBeNull();
  expect(await screen.findByText("web is no longer in the graph")).toBeTruthy();
  expect(location.search).toBe("");
});

it("does not ask for the build while the page is hidden", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  render(<App />);
  await row(/^web app/);
  const before = asked.filter((url) => url.pathname === "/api/status").length;
  await act(() => vi.advanceTimersByTimeAsync(90_000));
  expect(asked.filter((url) => url.pathname === "/api/status")).toHaveLength(before);
  hidden.mockRestore();
});

it("opens the details over a narrow page, and closing clears the selection and returns the focus", async () => {
  render(<App />);
  const link = await row(/^web app/);
  await userEvent.click(link);
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByRole("heading", { level: 2 }).textContent).toBe("web uses app");
  await userEvent.click(within(dialog).getByRole("button", { name: "Close" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(location.search).toBe("");
  expect(document.activeElement).toBe(link);
});

it("selects what the search finds", async () => {
  answers["/api/search"] = () =>
    Response.json({ total: 1, files: [{ path: "x/Nota #1.cs", name: "Nota #1.cs", group: "Módulo A & B #1" }] });
  render(<App />);
  await row(/^web app/);
  await userEvent.type(screen.getByRole("combobox"), "nota");
  await userEvent.click(await screen.findByRole("option", { name: /Nota #1/ }));
  expect(new URLSearchParams(location.search).get("group")).toBe("Módulo A & B #1");
});

/** `matches` for every width, or the width of the window in px. */
function wideWindow(matches: boolean | number = true) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: typeof matches === "number" ? matches >= Number(/min-width: (\d+)px/.exec(query)![1]) : matches,
    addEventListener() {},
    removeEventListener() {},
  }));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
}

it("starts with the matrix in a wide window and with the table in a narrow one", async () => {
  const { unmount } = render(<App />);
  expect(await screen.findByRole("grid")).toBeTruthy();
  unmount();
  wideWindow();
  render(<App />);
  expect(await screen.findByRole("application")).toBeTruthy();
  expect(screen.queryByRole("grid")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Table" }));
  expect(screen.getByRole("grid")).toBeTruthy();
});

it("selects from the matrix, opens the files, and Escape clears", async () => {
  wideWindow();
  render(<App />);
  (await screen.findByRole("application")).focus();
  await userEvent.keyboard("{ArrowDown}{Enter}");
  expect(new URLSearchParams(location.search).getAll("link")).toEqual(["web", "app"]);
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "File" }).disabled).toBe(false);
  await userEvent.keyboard("{Escape}");
  expect(location.search).toBe("");
});

it("opens the files of a selected group, and keeps the details beside a wide matrix", async () => {
  wideWindow();
  history.replaceState(null, "", "/?group=app");
  render(<App />);
  expect(await screen.findByRole("heading", { level: 2, name: "app" })).toBeTruthy();
  expect(screen.queryByRole("dialog")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "File" }));
  await screen.findByText(/Files of app/);
  expect(mapRequests().at(-1)!.searchParams.getAll("scope")).toEqual(["app"]);
  expect(screen.getByText(/Files of app/)).toBeTruthy();
});

it("points to the heaviest links against the order when nothing is selected", async () => {
  wideWindow();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: /Módulo A & B #1 uses app/ }));
  expect(new URLSearchParams(location.search).getAll("link")).toEqual(["Módulo A & B #1", "app"]);
});

it("leaves the focus alone when the page opens, and keeps it in the panel when its content changes", async () => {
  wideWindow();
  render(<App />);
  const heaviest = await screen.findByRole("button", { name: /Módulo A & B #1 uses app/ });
  expect(document.activeElement).toBe(document.body);
  await userEvent.click(heaviest);
  await screen.findByRole("button", { name: "See these files" });
  expect(document.activeElement).toBe(screen.getByRole("complementary", { name: "Details" }));
});

it("offers a visible way out of a selection beside the matrix", async () => {
  wideWindow();
  history.replaceState(null, "", "/?group=app");
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Clear selection" }));
  expect(location.search).toBe("");
  expect(screen.queryByRole("button", { name: "Clear selection" })).toBeNull();
});

it("gives a middle window to the matrix until something is selected, and never covers the selection", async () => {
  wideWindow(1100);
  const one: [["references", "EXTRACTED", number]] = [["references", "EXTRACTED", 1]];
  answers["/api/map"] = () => Response.json(makeMap(["web", "app", "core"], [[0, 1, one], [2, 0, one], [2, 1, one]]));
  render(<App />);
  expect(await screen.findByRole("application")).toBeTruthy();
  expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
  await userEvent.click(within(screen.getByRole("main")).getByRole("button", { name: "core" })); // named under the finding
  expect(screen.getByRole("complementary", { name: "Details" })).toBeTruthy();
  expect(screen.queryByRole("dialog")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Clear selection" }));
  expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
});

it("leaves no empty panel when the filters hide everything", async () => {
  wideWindow();
  history.replaceState(null, "", "/?off=EXTRACTED&off=INFERRED");
  render(<App />);
  await screen.findByRole("button", { name: "Show all" });
  expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
});

it("says that a selected link is gone, instead of blaming the filters", async () => {
  wideWindow();
  history.replaceState(null, "", "/?link=web&link=app");
  render(<App />);
  await screen.findByRole("button", { name: "See these files" });
  answers["/api/map"] = () =>
    Response.json(makeMap(["app", "web"], [[0, 1, [["references", "EXTRACTED", 1]]]], { build_id: "b2" }));
  answers["/api/status"] = () => Response.json({ ...status, build_id: "b2" });
  await act(async () => document.dispatchEvent(new Event("visibilitychange")));
  await userEvent.click(await screen.findByRole("button", { name: "Reload" }));
  expect(await screen.findByText("web no longer uses app")).toBeTruthy();
  expect(location.search).toBe("");
  expect(screen.queryByText(/The filters hide this link/)).toBeNull();
});

it("says that a link is not on this map when no rebuild removed it", async () => {
  wideWindow();
  history.replaceState(null, "", "/?link=app&link=web");
  render(<App />);
  expect(await screen.findByText("app does not use web on this map")).toBeTruthy();
});

it("forgets an old rebuild once the map is newer than it", async () => {
  let build = "b1";
  answers["/api/status"] = () => Response.json({ ...status, build_id: build });
  answers["/api/map"] = () => Response.json({ ...modules, build_id: build });
  render(<App />);
  await row(/^web app/);
  build = "b2";
  await act(async () => document.dispatchEvent(new Event("visibilitychange")));
  await userEvent.click(await screen.findByRole("button", { name: "Reload" }));
  await waitFor(() => expect(screen.queryByText("The graph was rebuilt")).toBeNull());
  build = "b3"; // and before the next look at the status, another question brings the newest map
  answers["/api/map"] = () =>
    Response.json(makeMap(["newest", "app"], [[0, 1, [["references", "EXTRACTED", 1]]]], { build_id: build }));
  await userEvent.click(screen.getByRole("checkbox", { name: /Include tests/ }));
  await row(/^newest app/);
  expect(screen.queryByText("The graph was rebuilt")).toBeNull();
});

/** The screen as `main.tsx` starts it, in a browser that prefers these languages. */
function renderFor(...languages: string[]) {
  vi.spyOn(navigator, "languages", "get").mockReturnValue(languages);
  return render(
    <LanguageProvider>
      <App />
    </LanguageProvider>,
  );
}
const forgetLanguage = () => {
  document.cookie = "ddocgraph_language=; max-age=0; path=/";
};

it.each([
  [["pt-PT", "en"], "pt", "Agrupar por"],
  [["de", "es-MX", "en"], "es", "Agrupar por"],
  [["de"], "en", "Group by"],
])("starts in the language of the browser: %s", async (languages, language, title) => {
  forgetLanguage();
  renderFor(...languages);
  expect(await screen.findByRole("heading", { name: title })).toBeTruthy();
  expect(document.documentElement.lang).toBe(language);
});

it("changes the language in place and remembers it", async () => {
  forgetLanguage();
  history.replaceState(null, "", "/?link=web&link=app");
  wideWindow();
  const { unmount } = renderFor("en");
  await screen.findByRole("button", { name: "See these files" });
  const before = asked.length;
  await userEvent.click(screen.getByRole("button", { name: /Português/ }));
  expect(screen.getByRole("button", { name: "Ver estes arquivos" })).toBeTruthy();
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("1 de 3 ligações vai contra a ordem calculada");
  expect(screen.getByRole("button", { name: /Português/ }).getAttribute("aria-pressed")).toBe("true");
  expect(location.search).toBe("?link=web&link=app");
  expect(asked.length).toBe(before); // nothing is asked again
  unmount();

  renderFor("en");
  expect(await screen.findByRole("button", { name: "Ver estes arquivos" })).toBeTruthy();
  forgetLanguage();
});

it("translates errors and notices that are already on the screen", async () => {
  forgetLanguage();
  history.replaceState(null, "", "/?group=nowhere");
  const { unmount } = renderFor("en");
  expect(await screen.findByText("nowhere is not on this map")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: /Español/ }));
  expect(screen.getByText("nowhere no está en este mapa")).toBeTruthy();
  unmount();

  forgetLanguage();
  history.replaceState(null, "", "/?grain=file&within=folder&scope=web");
  refuse = { status: 400, error: { code: "too_many_files", message: "Too many.", files: 1001, limit: 1000 } };
  renderFor("pt-BR");
  expect(await screen.findByText(/^A seleção tem 1\.001 arquivos e o mapa mostra no máximo 1\.000/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Voltar às pastas" })).toBeTruthy();
});

it("leaves no English on a screen in another language", async () => {
  forgetLanguage();
  wideWindow();
  history.replaceState(null, "", "/?group=app");
  answers["/api/freshness"] = () => Response.json({ ...FRESH, is_stale: true, added: 1 });
  const { container } = renderFor("pt");
  await screen.findByText("1 arquivo adicionado");
  const seen = [
    container.textContent!,
    ...[...container.querySelectorAll("[aria-label], [placeholder]")].flatMap((e) => [
      e.getAttribute("aria-label") ?? "",
      e.getAttribute("placeholder") ?? "",
    ]),
  ].join(" ");
  expect(seen).not.toMatch(/\b(the|of|and|by|files?|edges?|links?|layer|uses|used|select|show|check|open|clear|table)\b/i);
});

const path = () => screen.getByRole("navigation", { name: "Where you are" });

it("walks from module to module, and Back retraces every step", async () => {
  wideWindow();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "web" })); // in the list
  expect(location.search).toBe("?group=web");
  expect(path().textContent).toBe("Modules/web");
  await userEvent.click(within(screen.getByRole("complementary", { name: "Details" })).getByRole("button", { name: "app" }));
  expect(location.search).toBe("?group=app");
  await userEvent.click(screen.getByRole("button", { name: "5 edges, web uses app" }));
  expect(path().textContent).toBe("Modules/web uses app");
  history.back();
  expect(await screen.findByRole("heading", { level: 2, name: "app" })).toBeTruthy();
  history.back();
  expect(await screen.findByRole("heading", { level: 2, name: "web" })).toBeTruthy();
  history.back();
  await waitFor(() => expect(location.search).toBe(""));
});

it("adds no step for a second click on the same module", async () => {
  wideWindow();
  render(<App />);
  const row = await screen.findByRole("button", { name: "web" });
  await userEvent.click(row);
  const before = history.length;
  await userEvent.click(row);
  expect(history.length).toBe(before);
});

it("shows the way back from the files of a module", async () => {
  wideWindow();
  history.replaceState(null, "", "/?grain=file&within=module&scope=app&group=w.cs");
  render(<App />);
  await screen.findByText(/Files of app/);
  expect(path().textContent).toBe("Modules/app/Files/w.cs");
  await userEvent.click(within(path()).getByRole("button", { name: "Files" }));
  expect(new URLSearchParams(location.search).get("group")).toBeNull();
  await userEvent.click(within(path()).getByRole("button", { name: "app" }));
  expect(await screen.findByRole("heading", { level: 2, name: "app" })).toBeTruthy();
  await userEvent.click(within(path()).getByRole("button", { name: "Modules" }));
  expect(location.search).toBe("?grain=module");
});

it("shows the same map as a constellation, and keeps the selection between the views", async () => {
  wideWindow();
  history.replaceState(null, "", "/?group=app");
  const { container } = render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Constellation" }));
  expect(await screen.findByRole("img", { name: /^Constellation/ })).toBeTruthy();
  expect(screen.queryByRole("application")).toBeNull();
  expect(container.querySelectorAll("circle.star.is-chosen")).toHaveLength(1);
  expect(screen.getByText(/A larger dot has more files/).textContent).toContain("Red lines run against the order");
  await userEvent.click(screen.getByRole("button", { name: "Matrix" }));
  expect(screen.getByRole("application")).toBeTruthy();
  expect(location.search).toBe("?group=app");
});
