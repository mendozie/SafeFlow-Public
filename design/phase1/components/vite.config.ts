import path from "path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

// https://vite.dev/config/
export default defineConfig({
  optimizeDeps: { include: ["pdf-lib", "@pdf-lib/fontkit"] },
  server: {
    watch: { ignored: ["**/previews/**"] },
    host: "127.0.0.1",
    port: 8790,
    proxy: { "/api": "http://127.0.0.1:8000" },
    strictPort: true,
    fs: { allow: [path.resolve(import.meta.dirname, "..")] },
  },
  preview: { host: "127.0.0.1", port: 8791, strictPort: true, proxy: { "/api": "http://127.0.0.1:8000" } },
  plugins: [react(), tailwindcss()],
  build: {
    rollupOptions: {
      input: {
        workspace: path.resolve(import.meta.dirname, "index.html"),
        probe: path.resolve(import.meta.dirname, "probe.html"),
      },
    },
  },
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
})
