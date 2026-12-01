let guard: ((next?: string) => boolean) | null = null

export function setDraftGuard(next: ((next?: string) => boolean) | null) {
  guard = next
}

export function mayLeaveWorkspace(next?: string) {
  return guard?.(next) ?? true
}
