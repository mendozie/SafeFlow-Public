/** Apply an async result only while its selection is still current. */
export function latestRequest() {
  let revision = 0
  return {
    invalidate() {
      revision += 1
    },
    async run<T>(
      request: Promise<T>,
      success: (value: T) => void,
      failure?: (error: unknown) => void,
      settled?: () => void
    ): Promise<void> {
      const current = ++revision
      try {
        const value = await request
        if (current === revision) success(value)
      } catch (error) {
        if (current === revision) failure?.(error)
      } finally {
        if (current === revision) settled?.()
      }
    },
  }
}
