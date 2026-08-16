import { useState } from 'react'

import {
  useCatalystStatus,
  useDeployability,
  useDeployment,
  useDeployModel,
  useSaveToProject,
} from '../../api/hooks'
import type { DeploymentInfo, ModelMeta } from '../../api/schemas'
import { ErrorBanner } from '../../components/ErrorBanner'
import { InfoTip } from '../../components/InfoTip'

function suggestSlug(meta: ModelMeta): string {
  const base = (meta.label ?? `${meta.target_column}-model`)
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 50)
  const prefixed = /^[a-z]/.test(base) ? base : `m-${base}`
  return `${prefixed}-${meta.id.replace(/^mdl_/, '').slice(0, 6)}`
}

/**
 * Foundry actions for a finished model: commit the scoring artifacts to the
 * project repo's /models folder, and deploy the model as a live REST
 * endpoint on Catalyst Model Serving. Hidden entirely outside Foundry.
 */
export function DeployCard({ meta }: { meta: ModelMeta }) {
  const catalyst = useCatalystStatus()
  const status = catalyst.data
  if (!status || (!status.repo_available && !status.deploy_available)) return null
  return <DeployCardBody meta={meta} deployAvailable={status.deploy_available} />
}

function DeployCardBody({
  meta,
  deployAvailable,
}: {
  meta: ModelMeta
  deployAvailable: boolean
}) {
  const save = useSaveToProject(meta.id)
  const deployability = useDeployability(meta.id, deployAvailable)
  const deployment = useDeployment(meta.id, deployAvailable)
  const deploy = useDeployModel(meta.id)
  const [slug] = useState(() => suggestSlug(meta))

  const info: DeploymentInfo | null | undefined = deployment.data
  const canDeploy = deployAvailable && deployability.data?.deployable === true
  const busy = deploy.isPending || info?.status === 'deploying'

  return (
    <div className="card" style={{ marginBottom: '1rem' }}>
      <h2>
        Use this model in your project{' '}
        <InfoTip tip="Save the portable scoring kit into the project's git repository under /models, or publish the model as a live prediction endpoint on Catalyst Model Serving." />
      </h2>

      <ErrorBanner error={save.error} />
      <ErrorBanner error={deploy.error} />

      <div className="title-actions" style={{ marginTop: '0.5rem' }}>
        <button
          className="btn"
          disabled={save.isPending}
          onClick={() => save.mutate()}
          title="Commit model.json, feature_spec.json, predict.py and metrics to the project repository"
        >
          {save.isPending ? 'Saving…' : 'Save to project repo'}
        </button>
        {deployAvailable && (
          <button
            className="btn primary"
            disabled={!canDeploy || busy}
            onClick={() =>
              deploy.mutate({ name: meta.label ?? `Predict ${meta.target_column}`, slug })
            }
            title="Publish as a versioned REST endpoint (small profile, API-key auth)"
          >
            {busy ? 'Deploying…' : 'Deploy as endpoint'}
          </button>
        )}
      </div>

      {save.data && (
        <p className="small" style={{ marginTop: '0.5rem' }}>
          Saved to <code>{save.data.repo_path}</code>
          {save.data.commit_sha
            ? ` (commit ${save.data.commit_sha.slice(0, 8)})`
            : ' (no changes — already saved)'}
          .
        </p>
      )}

      {deployability.data?.reason && (
        <p className="muted small" style={{ marginTop: '0.5rem' }}>
          {deployability.data.reason}
        </p>
      )}

      {info && <DeploymentStatus info={info} />}
    </div>
  )
}

function DeploymentStatus({ info }: { info: DeploymentInfo }) {
  if (info.status === 'deploying') {
    return (
      <p className="muted small" style={{ marginTop: '0.5rem' }}>
        Deployment <code>{info.model_slug}</code> is starting — this usually
        takes under a minute…
      </p>
    )
  }
  if (info.status === 'failed') {
    return (
      <p className="small" style={{ marginTop: '0.5rem', color: 'var(--danger)' }}>
        Deployment failed: {info.error ?? 'unknown error'}
      </p>
    )
  }
  return (
    <div className="small" style={{ marginTop: '0.5rem' }}>
      <p>
        Live at <code>{info.endpoint_url}</code>
        {info.version !== null && ` (v${info.version})`}
      </p>
      {info.api_key && (
        <p>
          API key (also saved with the model): <code>{info.api_key}</code>
        </p>
      )}
      {info.endpoint_url && (
        <pre className="code-block" style={{ whiteSpace: 'pre-wrap' }}>
          {`curl -X POST "${info.endpoint_url}/infer" \\\n  -H "X-API-Key: ${info.api_key ?? '<your-key>'}" \\\n  -H "Content-Type: application/json" \\\n  -d '[{"column": value, ...}]'  # one object per row, all model inputs`}
        </pre>
      )}
    </div>
  )
}
