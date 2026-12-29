import { expect, it } from "vitest";
import { en } from "./en";
import { es } from "./es";
import { pt } from "./pt";

/** The plain texts below an object, with their place in it. */
function plain(value: unknown, at = ""): [string, string][] {
  if (typeof value === "string") return [[at, value]];
  if (typeof value !== "object" || value === null) return [];
  return Object.entries(value).flatMap(([key, below]) => plain(below, `${at}.${key}`));
}

it.each([["pt", pt], ["es", es]] as const)("leaves no text in English: %s", (_, texts) => {
  const same = new Set(plain(en).map(([at, text]) => `${at} ${text}`));
  expect(plain(texts).filter(([at, text]) => same.has(`${at} ${text}`))).toEqual([[".zoom", "Zoom"]]);
});

it("agrees in gender and number", () => {
  expect(pt.noLinks("folder").rest).toBe("entre estas pastas");
  expect(pt.noLinks("module").rest).toBe("entre estes módulos");
  expect(pt.backTo("folder")).toBe("Voltar às pastas");
  expect(pt.selectFirst("folder")).toBe("Selecione uma pasta primeiro");
  expect(pt.filesAdded(1)).toBe("1 arquivo adicionado");
  expect(pt.allOf("INFERRED", 1)).toBe("inferida");
  expect(pt.notOnMap(["a", "b"])).toBe("a e b não estão neste mapa");
  expect(es.noLinks("folder").rest).toBe("entre estas carpetas");
  expect(es.backTo("module")).toBe("Volver a los módulos");
  expect(es.selectFirst("module")).toBe("Selecciona un módulo primero");
  expect(es.linksAgainst(1, 9)).toEqual({ lead: "1 de 9 enlaces", rest: "va contra el orden calculado" });
});

it("writes numbers as the language does", () => {
  expect([en, pt, es].map((texts) => texts.count(26394))).toEqual(["26,394", "26.394", "26.394"]);
});
