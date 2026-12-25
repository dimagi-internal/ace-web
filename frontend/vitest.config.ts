import path from "path"
import { defineConfig } from "vitest/config"

// Standalone vitest config — separate from vite.config.ts so the prod
// build doesn't pull jsdom/RTL into its dependency graph. Just enough
// to run *.test.ts(x) under apps' src/ folder.
export default defineConfig({
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  // Use the automatic JSX runtime (matches the vite prod build) so .tsx
  // sources authored without `import React` — including the shared
  // canopy-ui primitives consumed here — transform correctly.
  // Without this, vitest's esbuild defaults to the classic runtime and the
  // package's Button/Badge/etc throw "React is not defined".
  esbuild: { jsx: "automatic" },
  // canopy-ui ships .tsx/.ts source (no prebuilt dist), so it must be
  // transformed rather than externalized as a normal node_modules dep.
  server: { deps: { inline: ["canopy-ui"] } },
  test: {
    environment: "jsdom",
    globals: true,
    include: ["src/**/*.{test,spec}.{ts,tsx}"],
    setupFiles: ["./src/test/setup.ts"],
    // Each file still gets a fresh page and fresh modules, but the worker keeps jsdom loaded:
    // starting it again for each of 122 files was the suite's largest cost (60 s of work, now 6).
    pool: "vmForks",
  },
})
