import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { makeMap } from "../testing";
import { Search } from "./Search";

const map = makeMap(["Orders.Web", "Billing.Core"], []);
let asked: { text: string; signal: AbortSignal }[];

beforeEach(() => {
  vi.useFakeTimers();
  asked = [];
  vi.stubGlobal("fetch", async (input: string, init: RequestInit) => {
    const text = new URL(input, location.origin).searchParams.get("q")!;
    asked.push({ text, signal: init.signal! });
    return Response.json({
      total: 72,
      files: [
        { path: "a/Order.cs", name: "Order.cs", group: "Orders.Web" },
        { path: "b/OrderLine.cs", name: "OrderLine.cs", group: "Billing.Core" },
      ],
    });
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

function show() {
  const onPick = vi.fn();
  render(<Search map={map} view={{ grain: "module", tests: "0" }} onPick={onPick} />);
  const box = screen.getByRole("combobox");
  return { onPick, box, type: (value: string) => fireEvent.change(box, { target: { value } }) };
}

it("waits 200 ms and cancels the request before", async () => {
  const { type } = show();
  type("or");
  await wait(150);
  type("ord");
  await wait(150);
  expect(asked).toEqual([]);
  await wait(50);
  expect(asked.map((a) => a.text)).toEqual(["ord"]);
  type("orde");
  expect(asked[0]!.signal.aborted).toBe(true);
});

it("picks with the arrows and Enter: groups first, then files", async () => {
  const { box, type, onPick } = show();
  type("order");
  await wait(200);
  expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
    "Orders.Web1 file",
    "Order.csOrders.Web",
    "OrderLine.csBilling.Core",
  ]);
  expect(screen.getByText("2 of 72 files")).toBeTruthy();
  fireEvent.keyDown(box, { key: "ArrowDown" });
  fireEvent.keyDown(box, { key: "ArrowDown" });
  fireEvent.keyDown(box, { key: "ArrowDown" });
  const active = box.getAttribute("aria-activedescendant")!;
  expect(document.getElementById(active)!.getAttribute("aria-selected")).toBe("true");
  fireEvent.keyDown(box, { key: "Enter" });
  expect(onPick).toHaveBeenCalledExactlyOnceWith("Billing.Core", "b/OrderLine.cs");
  expect(screen.queryByRole("listbox")).toBeNull();
});

it("picks the first result with Enter alone, and Escape closes", async () => {
  const { box, type, onPick } = show();
  type("order");
  await wait(200);
  fireEvent.keyDown(box, { key: "Escape" });
  expect(screen.queryByRole("listbox")).toBeNull();
  type("orders");
  await wait(200);
  fireEvent.keyDown(box, { key: "Enter" });
  expect(onPick).toHaveBeenCalledWith("Orders.Web", undefined);
});

it("says when nothing matches", async () => {
  vi.stubGlobal("fetch", async () => Response.json({ total: 0, files: [] }));
  const { type } = show();
  type("zzz");
  await wait(200);
  expect(screen.getByText('Nothing matches "zzz"')).toBeTruthy();
});
