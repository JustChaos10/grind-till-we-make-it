import { useLoaded } from './useLoaded'
import { datasetLabels, type FactoryMetadata } from './workbench'

const isMetadata = (value: FactoryMetadata) => typeof value?.dataset_type === 'string'

/** Says where the records on this page come from, as the planning pages do. */
export function AdminDataset({ refreshKey }: { refreshKey: number }) {
  const { data } = useLoaded<FactoryMetadata>('/api/factory/metadata', isMetadata, refreshKey)
  const synthetic = data?.dataset_type === 'synthetic' || data?.dataset_type === 'mixed'
  return (
    <span className={synthetic ? 'data-chip synthetic' : 'data-chip'}>
      {(data && datasetLabels[data.dataset_type]) ?? 'Data source not confirmed'}
    </span>
  )
}
