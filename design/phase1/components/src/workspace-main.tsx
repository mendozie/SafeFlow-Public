import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import "./index.css"
import "./workspace/shell.css"
import App from "./App"
import "./workspace/motion.css"

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
)
