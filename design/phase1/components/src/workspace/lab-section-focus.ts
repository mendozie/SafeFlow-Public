import { isMotionReduced } from "./motion-preference"

/** Move within the laboratory without changing the application's hash route. */
export function focusLabSection(id: string) {
  const target = document.getElementById(id)
  if (!target) return false
  if (!target.hasAttribute("tabindex")) target.tabIndex = -1
  target.focus({ preventScroll: true })
  const reduced =
    isMotionReduced() || matchMedia("(prefers-reduced-motion: reduce)").matches
  target.scrollIntoView({
    behavior: reduced ? "instant" : "smooth",
    block: "start",
  })
  return true
}
