import { afterEach, expect, it, vi } from "vitest";
import { ApiError, get } from "./api";

afterEach(() => vi.unstubAllGlobals());

function answer(body: string, status = 200) {
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(body, { status }));
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

it("encodes parameters and repeats lists", async () => {
  const fetch = answer('{"ok":true}');
  expect(await get("/api/map", { grain: "file", scope: ["A & B #1", "c+d"] })).toEqual({ ok: true });
  const url = new URL(String(fetch.mock.calls[0]![0]), "http://x");
  expect(url.pathname).toBe("/api/map");
  expect(url.searchParams.getAll("scope")).toEqual(["A & B #1", "c+d"]);
});

it("throws the failure of the server", async () => {
  answer('{"error":{"code":"no_graph","message":"No graph yet.","build_command":"run me","project":"shop"}}', 503);
  const error = await get("/api/map", {}).catch((e: unknown) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(error).toMatchObject({ code: "no_graph", message: "No graph yet.", buildCommand: "run me", values: { project: "shop" } });
});

it("survives an answer that is not JSON", async () => {
  answer("Internal Server Error", 500);
  await expect(get("/api/map", {})).rejects.toMatchObject({ code: "failed", values: { status: 500 } });
});

it("says when the server is gone", async () => {
  vi.stubGlobal("fetch", async () => {
    throw new TypeError("Failed to fetch");
  });
  await expect(get("/api/map", {})).rejects.toMatchObject({ code: "offline" });
});

it("passes a cancelled request on", async () => {
  vi.stubGlobal("fetch", async () => {
    throw new DOMException("stopped", "AbortError");
  });
  await expect(get("/api/map", {})).rejects.toMatchObject({ name: "AbortError" });
});
