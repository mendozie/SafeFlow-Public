import { readFileSync } from "node:fs"
import { fileURLToPath } from "node:url"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

export default defineConfig({
  base: "./",
  publicDir: "../public",
  resolve: {
    alias: { "@": fileURLToPath(new URL("../src", import.meta.url)) },
  },
  plugins: [
    react(),
    tailwindcss(),
    {
      name: "safeflow-notices",
      generateBundle() {
        const notices = [
          "../../../../NOTICE",
          "../../../../LICENSE",
          "../../../../licenses/Lucide.txt",
          "../SHADCN-LICENSE.md",
          "../../workspace/assets/OFL-Inter.txt",
        ].map((file) => readFileSync(new URL(file, import.meta.url), "utf8"))
        this.emitFile({
          type: "asset",
          fileName: "notices.txt",
          source: notices.join("\n\n"),
        })
      },
    },
  ],
  build: { license: { fileName: "licenses.md" } },
})
