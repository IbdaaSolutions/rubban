/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The built board ships inside the Python package and is served by the Rubban service.
export default defineConfig({
  plugins: [react()],
  base: "/",
  build: {
    outDir: "../src/rubban/service/static",
    emptyOutDir: true,
  },
  server: {
    proxy: {
      "/api": { target: "http://127.0.0.1:8420", ws: true },
      "/i18n": "http://127.0.0.1:8420",
      "/term": { target: "http://127.0.0.1:8420", ws: true },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    include: ["tests/unit/**/*.test.{ts,tsx}"],
  },
});
