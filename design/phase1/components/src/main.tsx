import { StrictMode } from "react"
import { createRoot } from "react-dom/client"

import "./index.css"
import Probe from "./Probe.tsx"

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Probe />
  </StrictMode>
)
