/** Place a new hint before allowing animated movement between chart points. */
export function positionFloatingHint(element: HTMLElement, x: number, y: number) {
  const rect = element.getBoundingClientRect()
  const initial = element.dataset.positioned !== "true" ||
    rect.left < 0 || rect.top < 0 ||
    rect.right > window.innerWidth || rect.bottom > window.innerHeight
  if (initial) element.style.transitionProperty = "opacity, transform"
  element.style.left = `${x}px`
  element.style.top = `${y}px`
  if (initial) {
    element.getBoundingClientRect()
    element.dataset.positioned = "true"
    requestAnimationFrame(() => element.style.removeProperty("transition-property"))
  }
}
