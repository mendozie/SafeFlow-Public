export type CaseSnapshot = {
  conclusion: string
  note: string
  revision: number
  last_change_id: string | null
}

export type CaseDraft = { conclusion: string; note: string }

export async function saveCaseRevision(
  send: (body: CaseDraft & { expected_revision: number | null; change_id: string }) => Promise<unknown>,
  read: () => Promise<CaseSnapshot | null>,
  draft: CaseDraft,
  expectedRevision: number | null,
  changeId: string
): Promise<{ status: "saved" | "conflict" | "unknown"; current: CaseSnapshot | null }> {
  let conflictResponse = false
  try {
    await send({ ...draft, expected_revision: expectedRevision, change_id: changeId })
  } catch (cause) {
    conflictResponse = typeof cause === "object" && cause !== null && "status" in cause && cause.status === 409
  }
  let current: CaseSnapshot | null
  try {
    current = await read()
  } catch {
    return { status: "unknown", current: null }
  }
  if (
    current?.last_change_id === changeId &&
    current.revision === (expectedRevision ?? 0) + 1 &&
    current.conclusion === draft.conclusion &&
    current.note === draft.note
  )
    return { status: "saved", current }
  if (conflictResponse || (current?.revision ?? null) !== expectedRevision)
    return { status: "conflict", current }
  return { status: "unknown", current }
}
