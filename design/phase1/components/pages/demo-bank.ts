import {
  createClientSession,
  recipients,
} from "../src/workspace/client-session.mjs"

// One rule from safeflow/rules.py, with a fixed synthetic payment history.
export const thresholdMinor = 500_000
const priorTransfers: Record<string, number> = { anna: 4, ivan: 0, elena: 2 }
export const contacts = recipients
  .filter(({ id }) => Object.hasOwn(priorTransfers, id))
  .map((contact) => ({
    ...contact,
    priorTransfers: priorTransfers[contact.id],
  }))

type Assessment = { priorTransfers: number; needsConfirmation: boolean }

export function createDemoBank() {
  const session = createClientSession()
  let assessment: Assessment | null = null
  const snapshot = () => ({ ...session.getSnapshot(), assessment })
  return {
    snapshot,
    send(recipientId: string, amount: string) {
      if (session.getSnapshot().transfer.stage !== "details") return snapshot()
      const contact = contacts.find(({ id }) => id === recipientId)
      if (!contact) throw new RangeError("Unknown demo contact")
      session.updateDraft({ recipientId, amount })
      session.review()
      const { transfer } = session.getSnapshot()
      if (transfer.stage === "review") {
        const needsConfirmation =
          contact.priorTransfers === 0 && transfer.minor >= thresholdMinor
        assessment = {
          priorTransfers: contact.priorTransfers,
          needsConfirmation,
        }
        session.check(needsConfirmation ? "confirmation" : "allow")
      }
      return snapshot()
    },
    confirm() {
      session.confirm()
      return snapshot()
    },
    cancel() {
      session.cancel()
      return snapshot()
    },
  }
}
