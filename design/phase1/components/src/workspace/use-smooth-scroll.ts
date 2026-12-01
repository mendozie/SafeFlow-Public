import { useEffect } from "react"
import { isMotionReduced, subscribeMotion } from "./motion-preference"

// Smooth only page-wheel input. Touch, keyboard and nested scrollers stay native.
export function useSmoothScroll() {
  useEffect(() => {
    let frame = 0
    let target = window.scrollY
    let last = 0
    const stop = () => { cancelAnimationFrame(frame); frame = 0; target = window.scrollY }
    const reduced = () => isMotionReduced() || matchMedia("(prefers-reduced-motion: reduce)").matches
    const tick = (time: number) => {
      const elapsed = last ? Math.max(1, Math.min(40, time - last)) : 16
      last = time
      const max = Math.max(0, document.documentElement.scrollHeight - innerHeight)
      target = Math.max(0, Math.min(target, max))
      const distance = target - window.scrollY
      if (Math.abs(distance) <= 1 || reduced()) {
        if (!reduced()) window.scrollTo({ top: target, behavior: "instant" })
        stop(); return
      }
      const before = window.scrollY
      window.scrollTo({ top: before + distance * (1 - Math.exp(-elapsed / 65)), behavior: "instant" })
      // Rounded CSS pixels and a locked document must never leave an idle RAF loop.
      if (window.scrollY === before) {
        window.scrollTo({ top: target, behavior: "instant" })
        stop(); return
      }
      frame = requestAnimationFrame(tick)
    }
    const wheel = (event: WheelEvent) => {
      if (reduced() || event.defaultPrevented || !event.cancelable || event.ctrlKey || event.metaKey || event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY)) { stop(); return }
      if (event.deltaMode === 0 && (Math.abs(event.deltaY) < 40 || !Number.isInteger(event.deltaY))) { stop(); return }
      let element = event.target instanceof Element ? event.target : null
      while (element && element !== document.body && element !== document.documentElement) {
        if (element.matches("input, textarea, select, [contenteditable], [role=dialog], [role=listbox]")) { stop(); return }
        const css = getComputedStyle(element)
        if (/(auto|scroll)/.test(css.overflowY) && element.scrollHeight > element.clientHeight + 1) { stop(); return }
        element = element.parentElement
      }
      const max = Math.max(0, document.documentElement.scrollHeight - innerHeight)
      const delta = event.deltaY * (event.deltaMode === 1 ? 20 : event.deltaMode === 2 ? innerHeight : 1)
      const next = Math.max(0, Math.min((frame ? target : window.scrollY) + delta, max))
      if (next === window.scrollY && !frame) return
      event.preventDefault()
      target = next
      if (!frame) { last = 0; frame = requestAnimationFrame(tick) }
    }
    window.addEventListener("wheel", wheel, { passive: false })
    window.addEventListener("keydown", stop)
    window.addEventListener("pointerdown", stop)
    window.addEventListener("touchstart", stop, { passive: true })
    window.addEventListener("hashchange", stop)
    const unsubscribe = subscribeMotion(stop)
    return () => {
      stop(); unsubscribe()
      window.removeEventListener("wheel", wheel)
      window.removeEventListener("keydown", stop)
      window.removeEventListener("pointerdown", stop)
      window.removeEventListener("touchstart", stop)
      window.removeEventListener("hashchange", stop)
    }
  }, [])
}
