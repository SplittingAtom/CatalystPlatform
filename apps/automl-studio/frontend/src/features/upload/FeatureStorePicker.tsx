import { useState } from 'react'

import { useFeatureSources, useImportFeatureSource } from '../../api/hooks'
import { ErrorBanner } from '../../components/ErrorBanner'

/**
 * Feature Store browser: feature views and ready training datasets from the
 * Catalyst Data Lake, importable as studio datasets with one click.
 * Rendered only when the studio reports lake connectivity.
 */
export function FeatureStorePicker({
  onImported,
}: {
  onImported: (datasetId: string) => void
}) {
  const sources = useFeatureSources(true)
  const importSource = useImportFeatureSource()
  const [pendingId, setPendingId] = useState<string | null>(null)

  if (sources.isLoading) return <p className="muted">Loading the Feature Store…</p>
  if (sources.error) return <ErrorBanner error={sources.error} />
  if (!sources.data || sources.data.length === 0) {
    return <p className="muted">No feature views are published yet.</p>
  }

  const handlePick = (sourceId: string) => {
    setPendingId(sourceId)
    importSource.mutate(sourceId, {
      onSuccess: (dataset) => onImported(dataset.id),
      onSettled: () => setPendingId(null),
    })
  }

  return (
    <>
      <ErrorBanner error={importSource.error} />
      <div className="sample-grid">
        {sources.data.map((source) => (
          <button
            key={source.id}
            className="sample-card"
            disabled={importSource.isPending}
            onClick={() => handlePick(source.id)}
            title={`Import ${source.table} from the data lake and start configuring a model`}
          >
            <h3>
              {pendingId === source.id ? 'Importing… ' : ''}
              {source.name}
            </h3>
            <p className="muted small">
              {source.description ??
                (source.entity
                  ? `Features for the ${source.entity} entity.`
                  : 'A training dataset from the feature store.')}
            </p>
            <span className="chip">
              {source.kind === 'feature_view' ? 'Feature view' : 'Training dataset'} ·{' '}
              {source.table}
              {source.columns.length > 0 && ` · ${source.columns.length} features`}
            </span>
          </button>
        ))}
      </div>
    </>
  )
}
