import { readFileSync } from "node:fs"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

export default defineConfig({
  base: "./",
  plugins: [
    react(),
    {
      name: "safeflow-notices",
      generateBundle() {
        const notices = [
          "../../../../NOTICE",
          "../../../../LICENSE",
          "../../../../licenses/Lucide.txt",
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
