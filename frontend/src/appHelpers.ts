import type { OperationPin } from './DataDetails'

/** Add a pin group, or remove it when every member is already pinned. */
export function togglePinGroup(current: OperationPin[], group: OperationPin[]) {
  const selected = new Set(current.map((item) => item.id))
  const additions = group.filter((item) => !selected.has(item.id))
  if (additions.length > 0) return [...current, ...additions]
  const groupIds = new Set(group.map((item) => item.id))
  return current.filter((item) => !groupIds.has(item.id))
}

export const samePlacement = (
  a: Pick<OperationPin, 'work_order_id' | 'stage' | 'resource_id' | 'start_hour' | 'end_hour'>,
  b: Pick<OperationPin, 'work_order_id' | 'stage' | 'resource_id' | 'start_hour' | 'end_hour'>,
) =>
  a.work_order_id === b.work_order_id &&
  a.stage === b.stage &&
  a.resource_id === b.resource_id &&
  Math.abs(a.start_hour - b.start_hour) < 1e-6 &&
  Math.abs(a.end_hour - b.end_hour) < 1e-6
export const planningAlertTitle = (message: string) => {
  if (/active bottleneck/i.test(message)) return 'Modeled busy-hours signal'
  if (/queue has/i.test(message)) return 'Stage queue'
  return 'Planning signal'
}
export const formatPlanningAlert = (alert: string) =>
  alert.replace(/active bottleneck/gi, 'modeled busy-hours signal')

export const comparableHorizons = (
  reference: number | null | undefined,
  result: number | null | undefined,
) => reference != null && result != null && reference === result

export function throughputCaption(
  reference: number | null | undefined,
  result: number | null | undefined,
  resultLabel: string,
) {
  if (comparableHorizons(reference, result)) {
    return `Orders completed counts planned orders that finish within ${reference} hours.`
  }
  const horizon = (value: number | null | undefined) =>
    value == null ? 'not provided' : `${value} hours`
  return `Orders completed is counted over different hours: reference ${horizon(reference)}; ${resultLabel} ${horizon(result)}. The two counts cannot be compared.`
}

/** Version 1 records predate the reproducibility flag; version 2 states it. */
export function verifiableReplay(
  verification?: { version: number; reproducible?: boolean } | null,
): boolean {
  return (
    verification?.version === 1 ||
    (verification?.version === 2 && verification.reproducible === true)
  )
}
