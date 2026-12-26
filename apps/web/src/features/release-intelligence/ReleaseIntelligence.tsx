import { AlertTriangle, GitPullRequest, LoaderCircle, Rocket, Sparkles } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { NoProduct } from '../../components/ui'
import { apiRequest } from '../../lib/api'
import { points } from '../../lib/format'
import { useProducts } from '../../products/product-context'

interface Release {
  id: string
  name: string
  version: string
  description: string
  status: string
  released_at: string
}

interface PullRequest {
  id: string
  number: number
  title: string
  description: string
  status: string
  author: string | null
  labels: string[]
  affected_platforms: string[]
}

interface Feature {
  id: string
  key: string
  name: string
  area: string
  owner: string | null
  affected_platforms: string[]
}

interface Deployment {
  id: string
  environment: string
  status: string
  deployed_at: string
  commit_sha: string | null
}

interface ReleaseDetail extends Release {
  pull_requests: PullRequest[]
  features: Feature[]
  deployments: Deployment[]
}

interface ImpactPeriod {
  start_at: string
  end_at: string
  entered_users: number
  converted_users: number
  conversion_rate: number
}

interface ImpactResult {
  release_id: string
  release_name: string
  release_version: string
  deployment_environment: string
  deployment_at: string
  before: ImpactPeriod
  after: ImpactPeriod
  absolute_change: number
  relative_change: number | null
  related_pull_requests: PullRequest[]
  related_features: Feature[]
  segment_before: Array<{ segment: string; entered_users: number; converted_users: number; conversion_rate: number }>
  segment_after: Array<{ segment: string; entered_users: number; converted_users: number; conversion_rate: number }>
  evidence: string
}

function percent(value: number) {
  return `${(value * 100).toFixed(1)}%`
}

function formatDate(value: string) {
  return new Date(value).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

export default function ReleaseIntelligence() {
  const { products, productId, loading } = useProducts()
  if (!loading && products.length === 0) return <NoProduct />
  // A new key drops the open release when the product changes.
  return <Releases key={productId} productId={productId} />
}

function Releases({ productId }: { productId: string }) {
  const [releases, setReleases] = useState<Release[]>([])
  const [selected, setSelected] = useState<ReleaseDetail | null>(null)
  const [impact, setImpact] = useState<ImpactResult | null>(null)
  const [loading, setLoading] = useState(true)
  const [detailLoading, setDetailLoading] = useState(false)
  const [error, setError] = useState('')
  // Only the release opened last may fill the panel.
  const wanted = useRef('')

  useEffect(() => {
    if (!productId) {
      return
    }
    let active = true
    apiRequest<Release[]>(`/releases?product_id=${encodeURIComponent(productId)}&limit=200&offset=0`)
      .then((items) => {
        if (!active) return
        setReleases(items)
        const latest = items.find((item) => item.status === 'deployed') ?? items[0]
        if (latest) void openRelease(latest.id)
      })
      .catch((requestError) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'Unable to load releases')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [productId])

  async function openRelease(releaseId: string) {
    wanted.current = releaseId
    const stale = () => wanted.current !== releaseId
    setDetailLoading(true)
    setError('')
    setSelected(null)
    setImpact(null)
    try {
      const detail = await apiRequest<ReleaseDetail>(`/releases/${releaseId}`)
      if (stale()) return
      setSelected(detail)
      if (!detail.deployments.length) return
      try {
        const comparison = await apiRequest<ImpactResult>(`/releases/${releaseId}/impact`, {
          method: 'POST',
          body: JSON.stringify({
            steps: ['app_opened', 'checkout_started', 'payment_completed'],
            window_days: 14,
            segment_dimension: 'operating_system',
          }),
        })
        if (!stale()) setImpact(comparison)
      } catch (impactError) {
        if (!stale() && impactError instanceof Error) setError(impactError.message)
      }
    } catch (requestError) {
      if (!stale()) setError(requestError instanceof Error ? requestError.message : 'Unable to load release')
    } finally {
      if (!stale()) setDetailLoading(false)
    }
  }

  const productionCount = releases.filter((release) =>
    release.status === 'deployed',
  ).length
  const featureCount = new Set(
    selected?.features.map((feature) => feature.id) ?? [],
  ).size

  return (
    <div className="ri-page">
      <div className="ri-toolbar">
        <div>
          <h2>Release timeline</h2>
        </div>
      </div>

      {error && <div className="ri-error" role="alert">{error}</div>}

      {loading ? (
        <div className="ri-loading"><LoaderCircle className="spin" size={18} /> Loading releases…</div>
      ) : (
        <>
          <div className="ri-metrics three">
            <article><span>Total releases</span><strong>{releases.length}</strong><small>Within current history</small></article>
            <article><span>Deployed releases</span><strong>{productionCount}</strong><small>Recorded as deployed</small></article>
            <article><span>Selected features</span><strong>{featureCount}</strong><small>For open release</small></article>
          </div>

          {releases.length === 0 ? (
            <section className="ri-empty">
              <Rocket size={22} />
              <h3>No releases found</h3>
              <p>Create releases or seed the ShopEase engineering dataset to begin tracing changes.</p>
            </section>
          ) : (
            <div className="ri-layout">
              <section className="ri-timeline">
                {releases.map((release) => (
                  <button
                    key={release.id}
                    className={selected?.id === release.id ? 'ri-release-row active' : 'ri-release-row'}
                    onClick={() => void openRelease(release.id)}
                  >
                    <span className="ri-release-dot" />
                    <div>
                      <strong>{release.name}</strong>
                      <small>{release.version} · {formatDate(release.released_at)}</small>
                    </div>
                    <span className={`ri-status ${release.status}`}>{release.status.replaceAll('_', ' ')}</span>
                  </button>
                ))}
              </section>

              <section className="ri-detail">
                {detailLoading ? (
                  <div className="ri-loading"><LoaderCircle className="spin" size={18} /> Loading release detail…</div>
                ) : selected ? (
                  <>
                    <div className="ri-detail-heading">
                      <div>
                        <p>{selected.version}</p>
                        <h3>{selected.name}</h3>
                        <small>{formatDate(selected.released_at)}</small>
                      </div>
                      <span className={`ri-status ${selected.status}`}>{selected.status.replaceAll('_', ' ')}</span>
                    </div>

                    <p className="ri-description">{selected.description || 'No change description recorded.'}</p>

                    <div className="ri-detail-grid">
                      <article>
                        <h4><GitPullRequest size={15} /> Pull requests</h4>
                        {selected.pull_requests.length === 0 ? (
                          <p>No pull requests mapped.</p>
                        ) : selected.pull_requests.map((pr) => (
                          <div className="ri-list-row" key={pr.id}>
                            <strong>#{pr.number} {pr.title}</strong>
                            <span>{pr.status} · {pr.author ?? 'Unknown author'}</span>
                          </div>
                        ))}
                      </article>
                      <article>
                        <h4><Sparkles size={15} /> Features changed</h4>
                        {selected.features.length === 0 ? (
                          <p>No features mapped.</p>
                        ) : selected.features.map((feature) => (
                          <div className="ri-list-row" key={feature.id}>
                            <strong>{feature.name}</strong>
                            <span>{feature.area} · {feature.owner ?? 'Unowned'}</span>
                          </div>
                        ))}
                      </article>
                    </div>

                    <div className="ri-deployments">
                      <h4>Deployment history</h4>
                      {selected.deployments.length === 0 ? (
                        <p>No deployments recorded.</p>
                      ) : selected.deployments.map((deployment) => (
                        <div key={deployment.id} className="ri-list-row">
                          <strong>{deployment.environment}</strong>
                          <span>{deployment.status} · {formatDate(deployment.deployed_at)}{deployment.commit_sha ? ` · ${deployment.commit_sha.slice(0, 8)}` : ''}</span>
                        </div>
                      ))}
                    </div>

                    {impact ? (
                      <section className="ri-impact">
                        <h4><AlertTriangle size={15} /> Product impact context</h4>
                        <div className="ri-impact-metrics">
                          <div><span>Before</span><strong>{percent(impact.before.conversion_rate)}</strong><small>{impact.before.entered_users} entered</small></div>
                          <div><span>After</span><strong>{percent(impact.after.conversion_rate)}</strong><small>{impact.after.entered_users} entered</small></div>
                          <div><span>Absolute change</span><strong>{points(impact.absolute_change)}</strong><small>{impact.relative_change === null ? 'Relative change unavailable' : `${percent(impact.relative_change)} relative`}</small></div>
                        </div>
                        {impact.related_features.length > 0 && (
                          <p className="ri-impact-note">Related features: {impact.related_features.map((feature) => feature.name).join(', ')}</p>
                        )}
                        {impact.segment_before.length > 0 && (
                          <div className="ri-segments">
                            {impact.segment_after.map((afterSegment) => {
                              const beforeSegment = impact.segment_before.find((item) => item.segment === afterSegment.segment)
                              return (
                                <div key={afterSegment.segment}>
                                  <span>{afterSegment.segment}</span>
                                  <strong>{beforeSegment ? percent(beforeSegment.conversion_rate) : '—'} → {percent(afterSegment.conversion_rate)}</strong>
                                </div>
                              )
                            })}
                          </div>
                        )}
                        <p className="ri-evidence">{impact.evidence}</p>
                      </section>
                    ) : (
                      <section className="ri-impact ri-impact-empty">
                        <h4>Product impact context</h4>
                        <p>There is nothing to compare yet. This needs a successful production deployment and events before and after it.</p>
                      </section>
                    )}
                  </>
                ) : (
                  <div className="ri-detail-empty">Select a release to inspect engineering and product-impact context.</div>
                )}
              </section>
            </div>
          )}
        </>
      )}
    </div>
  )
}
