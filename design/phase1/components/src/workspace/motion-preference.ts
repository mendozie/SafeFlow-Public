type MotionMode = "full" | "system" | "minimal"
const key = "safeflow.motion"
let mode: MotionMode = "full"
try {
  const saved = localStorage.getItem(key)
  if (saved === "system" || saved === "minimal" || saved === "full") mode = saved
} catch { /* The control remains usable when browser storage is unavailable. */ }
document.documentElement.dataset.motion = mode
export const motionMode = () => mode
export function isMotionReduced() {
  return mode === "minimal" || (mode === "system" && matchMedia("(prefers-reduced-motion: reduce)").matches)
}
export function setMotionMode(value: string) {
  if (value !== "full" && value !== "system" && value !== "minimal") return
  mode = value
  document.documentElement.dataset.motion = mode
  try { localStorage.setItem(key, mode) } catch { /* Keep this session's choice. */ }
  if (isMotionReduced()) document.getAnimations().forEach(animation => animation.cancel())
  window.dispatchEvent(new Event("safeflow-motion"))
}
export function subscribeMotion(callback: () => void) {
  const media = matchMedia("(prefers-reduced-motion: reduce)")
  window.addEventListener("safeflow-motion", callback)
  const onSystemChange = () => {
    if (isMotionReduced()) document.getAnimations().forEach(animation => animation.cancel())
    callback()
  }
  media.addEventListener("change", onSystemChange)
  return () => {
    window.removeEventListener("safeflow-motion", callback)
    media.removeEventListener("change", onSystemChange)
  }
}
