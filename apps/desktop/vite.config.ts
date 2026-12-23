import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Tauri dev expects a fixed port and a plain HTTP origin.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    watch: {
      // src-tauri/target is Cargo output (~1 GB, rewritten live during
      // `tauri dev` compiles) — watching it races Cargo on Windows and
      // EBUSY-crashes the dev server. Rust sources keep their own
      // rebuild trigger via the tauri CLI, not vite.
      ignored: ["**/src-tauri/target/**"],
    },
  },
  envPrefix: ["VITE_", "TAURI_"],
  build: {
    target: "es2022",
    chunkSizeWarningLimit: 1200,
  },
});
