import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig(({ command, mode }) => {
  const serving = command === "serve" && mode !== "test";
  const target = process.env.DDOCGRAPH_VIEW_URL;
  if (serving && !target) {
    throw new Error("Set DDOCGRAPH_VIEW_URL to the address that `ddocgraph view --no-open` prints");
  }
  return {
    plugins: [react()],
    build: {
      outDir: "../src/ddocgraph/view/static",
      emptyOutDir: true,
      assetsInlineLimit: 0, // the content security policy refuses data: addresses
      license: { fileName: "licenses.md" },
    },
    server: serving ? { proxy: { "/api": { target, changeOrigin: true } } } : {},
    test: { environment: "jsdom", globals: true },
  };
});
