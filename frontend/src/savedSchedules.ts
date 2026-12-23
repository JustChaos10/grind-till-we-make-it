import { planNames } from './format'
import type { InputProvenance, Metrics, ScenarioModifiers, SolverProvenance } from './types'

export type Version = {
  id: string
  created_at: string
  archived_at: string | null
  mode: string
  metrics?: Partial<Metrics> | null
  input_snapshot_id: string | null
  provenance:
    | (InputProvenance &
        SolverProvenance & {
          scenario_name?: string
          scenario_inputs?: ScenarioModifiers
          reference_schedule_version_id?: string
          replay_snapshot_version?: number
          replay_verification?: { version: number; reproducible?: boolean } | null
        })
    | null
  provenance_note: string
}

export type Operation = {
  id: string
  work_order_id: string
  /** Missing when the order has since been removed. */
  wo_number?: string | null
  resource_id: string
  stage: string
  start_hour: number
  end_hour: number
  batch_id: string | null
  modeled_wait_hours: number
}

export type ScheduleDetail = Version & { operations: Operation[]; time_origin: string }

const modes: Record<string, string> = {
  NAIVE_ERP: planNames.baseline,
  INDOFLOW_OPTIMIZED: planNames.optimized,
  SCENARIO: 'Scenario plan',
  SCENARIO_REFERENCE: 'Scenario reference',
}

export const planName = (version: Pick<Version, 'mode' | 'provenance'>) =>
  version.provenance?.scenario_name ?? modes[version.mode] ?? version.mode
