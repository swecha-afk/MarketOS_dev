import {
  AlertTriangle,
  ArrowUpRight,
  LoaderCircle,
  RefreshCw,
} from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { NoProduct } from '../../components/ui'
import { apiRequest } from '../../lib/api'
import { sentence } from '../../lib/format'
import { useProducts } from '../../products/product-context'

interface EventItem {
  id: string
  event_name: string
  event_timestamp: string
  user_id: string | null
  anonymous_id: string | null
  device: string | null
}

interface EventPage {
  items: EventItem[]
  total: number
  limit: number
  offset: number
}

interface FunnelStep {
  event_name: string
  users: number
  conversion_from_previous: number | null
  dropoff_users: number | null
  dropoff_rate: number | null
}

interface FunnelResult {
  steps: FunnelStep[]
  entered_users: number
  converted_users: number
  overall_conversion_rate: number
}

interface TrendPoint {
  day: string
  entered_users: number
  converted_users: number
  conversion_rate: number
}

interface Segment {
  segment: string
  entered_users: number
  converted_users: number
  overall_conversion_rate: number
}

interface CohortPeriod {
  period_index: number
  active_users: number
  retention_rate: number
  complete: boolean
}

interface Cohort {
  cohort_week: string
  users: number
  periods: CohortPeriod[]
}

interface Anomaly {
  day: string
  observed_value: number
  baseline_mean: number
  direction: string
  classification: string
  confirmed_product_issue: boolean
}

interface AnomalyPoint {
  day: string
  value: number | null
  baseline_mean: number | null
  is_anomaly: boolean
}

interface AnomalyResult {
  metric: string
  steps: string[] | null
  points: AnomalyPoint[]
  anomalies: Anomaly[]
  interpretation: string
}

interface DashboardData {
  events: EventPage
  funnel: FunnelResult
  trends: { points: TrendPoint[] }
  segments: { segments: Segment[] }
  cohorts: { cohorts: Cohort[] }
  anomalies: AnomalyResult
}

const FUNNEL_STEPS = [
  'app_opened',
  'product_viewed',
  'add_to_cart',
  'checkout_started',
  'address_submitted',
  'payment_initiated',
  'payment_completed',
]
const SEGMENT_DIMENSIONS = [
  { value: 'device', label: 'Device' },
  { value: 'operating_system', label: 'Operating system' },
  { value: 'app_version', label: 'App version' },
  { value: 'country', label: 'Country' },
  { value: 'user_type', label: 'User type' },
  { value: 'acquisition_channel', label: 'Acquisition channel' },
]
const DATE_RANGES = [
  { days: 7, label: 'Last 7 days' },
  { days: 14, label: 'Last 14 days' },
  { days: 30, label: 'Last 30 days' },
  { days: 90, label: 'Last 90 days' },
]
const COHORT_DEFINITIONS = [
  { value: 'first_activity', label: 'First activity' },
  { value: 'registration', label: 'Registration' },
  { value: 'first_purchase', label: 'First purchase' },
]

function selectedDateRange(days: number) {
  const endAt = new Date()
  const startAt = new Date(endAt)
  startAt.setUTCDate(startAt.getUTCDate() - days + 1)
  startAt.setUTCHours(0, 0, 0, 0)
  return { startAt: startAt.toISOString(), endAt: endAt.toISOString() }
}

function percent(value: number) {
  return `${(value * 100).toFixed(1)}%`
}

async function loadDashboard(
  selectedProductId: string,
  dimension: string,
  dateRangeDays: number,
  cohortDefinition: string,
): Promise<DashboardData> {
  const { startAt, endAt } = selectedDateRange(dateRangeDays)
  const eventQuery = new URLSearchParams({
    product_id: selectedProductId,
    start_at: startAt,
    end_at: endAt,
    limit: '8',
    offset: '0',
  })
  const funnelPayload = {
    steps: FUNNEL_STEPS,
    start_at: startAt,
    end_at: endAt,
    product_id: selectedProductId,
  }
  const [events, funnel, trends, segments, cohorts, anomalies] = await Promise.all([
    apiRequest<EventPage>(`/events?${eventQuery.toString()}`),
    apiRequest<FunnelResult>('/analytics/funnel', {
      method: 'POST',
      body: JSON.stringify(funnelPayload),
    }),
    apiRequest<{ points: TrendPoint[] }>('/analytics/trends', {
      method: 'POST',
      body: JSON.stringify({
        ...funnelPayload,
      }),
    }),
    apiRequest<{ segments: Segment[] }>('/analytics/segments', {
      method: 'POST',
      body: JSON.stringify({ ...funnelPayload, dimension }),
    }),
    apiRequest<{ cohorts: Cohort[] }>('/analytics/cohorts', {
      method: 'POST',
      body: JSON.stringify({
        start_at: startAt,
        end_at: endAt,
        product_id: selectedProductId,
        cohort_periods: 12,
        cohort_definition: cohortDefinition,
      }),
    }),
    apiRequest<AnomalyResult>('/analytics/anomalies', {
      method: 'POST',
      body: JSON.stringify({
        metric: 'funnel_conversion',
        steps: FUNNEL_STEPS,
        start_at: startAt,
        end_at: endAt,
        product_id: selectedProductId,
        rolling_window_days: 7,
        minimum_baseline_periods: 5,
        z_threshold: 3,
      }),
    }),
  ])
  return { events, funnel, trends, segments, cohorts, anomalies }
}

function ProductIntelligence() {
  const { products, productId: selectedProductId, loading: loadingProducts } = useProducts()
  const [dimension, setDimension] = useState('device')
  const [dateRangeDays, setDateRangeDays] = useState(30)
  const [cohortDefinition, setCohortDefinition] = useState('first_activity')
  const [data, setData] = useState<DashboardData | null>(null)
  const [loadedQueryKey, setLoadedQueryKey] = useState('')
  const [loadingData, setLoadingData] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!selectedProductId) return
    let active = true
    const queryKey = `${selectedProductId}:${dimension}:${dateRangeDays}:${cohortDefinition}`
    loadDashboard(selectedProductId, dimension, dateRangeDays, cohortDefinition)
      .then((result) => {
        if (active) {
          setData(result)
          setLoadedQueryKey(queryKey)
        }
      })
      .catch((requestError: unknown) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'Unable to load product analytics')
      })
    return () => {
      active = false
    }
  }, [cohortDefinition, dateRangeDays, dimension, selectedProductId])

  async function refresh() {
    if (!selectedProductId) return
    setLoadingData(true)
    setError('')
    try {
      const result = await loadDashboard(selectedProductId, dimension, dateRangeDays, cohortDefinition)
      setData(result)
      setLoadedQueryKey(`${selectedProductId}:${dimension}:${dateRangeDays}:${cohortDefinition}`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Unable to load product analytics')
    } finally {
      setLoadingData(false)
    }
  }

  const trendData = useMemo(
    () => data?.trends.points.map((point) => ({
      ...point,
      dayLabel: new Date(point.day).toLocaleDateString(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' }),
    })) ?? [],
    [data],
  )
  const currentQueryKey = `${selectedProductId}:${dimension}:${dateRangeDays}:${cohortDefinition}`
  const waitingForAnalytics = Boolean(selectedProductId && loadedQueryKey !== currentQueryKey && !error)
  const displayData = loadedQueryKey === currentQueryKey ? data : null

  if (loadingProducts) {
    return <div className="pi-loading"><LoaderCircle className="spin" size={20} /> Loading products…</div>
  }

  if (products.length === 0) return <NoProduct />

  const anomaly = displayData?.anomalies.anomalies[0]

  return (
    <div className="pi-page">
      <div className="pi-toolbar">
        <div>
          <h2>Product performance</h2>
        </div>
        <div className="pi-controls">
          <select
            aria-label="Date range"
            value={dateRangeDays}
            onChange={(event) => {
              setError('')
              setDateRangeDays(Number(event.target.value))
            }}
          >
            {DATE_RANGES.map((range) => (
              <option key={range.days} value={range.days}>{range.label}</option>
            ))}
          </select>
          <button
            className="pi-icon-button"
            aria-label="Refresh analytics"
            onClick={() => {
              void refresh()
            }}
            disabled={loadingData}
          >
            {loadingData ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />}
          </button>
        </div>
      </div>

      {error && <div className="pi-error-banner" role="alert">{error}</div>}
      {waitingForAnalytics || (loadingData && !displayData) ? (
        <div className="pi-loading"><LoaderCircle className="spin" size={20} /> Loading analytics…</div>
      ) : displayData ? (
        <>
          <div className="pi-metrics">
            <article className="pi-metric-card">
              <span>Events ingested</span>
              <strong>{displayData.events.total.toLocaleString()}</strong>
              <small>Last {dateRangeDays} days</small>
            </article>
            <article className="pi-metric-card">
              <span>Funnel entrants</span>
              <strong>{displayData.funnel.entered_users.toLocaleString()}</strong>
              <small>Users who opened the app</small>
            </article>
            <article className="pi-metric-card">
              <span>Checkout completion</span>
              <strong>{percent(displayData.funnel.overall_conversion_rate)}</strong>
              <small>{displayData.funnel.converted_users.toLocaleString()} completed</small>
            </article>
            <article className="pi-metric-card">
              <span>Unusual days</span>
              <strong>{displayData.anomalies.anomalies.length}</strong>
              <small>In daily checkout conversion</small>
            </article>
          </div>

          <section className="pi-chart-card pi-trend-card">
            <div className="pi-section-heading">
              <div><h3>Conversion trend</h3><p>Daily users completing the funnel on the same UTC day</p></div>
              <span className="pi-legend"><i /> Conversion</span>
            </div>
            <div className="pi-chart">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={trendData} margin={{ top: 8, right: 12, bottom: 0, left: -12 }}>
                  <defs>
                    <linearGradient id="conversionFill" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#5b47e0" stopOpacity={0.19} />
                      <stop offset="95%" stopColor="#5b47e0" stopOpacity={0.01} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke="#e4e2ee" vertical={false} />
                  <XAxis dataKey="dayLabel" tickLine={false} axisLine={false} tick={{ fill: '#52515d', fontSize: 11 }} />
                  <YAxis domain={[0, 1]} tickFormatter={(value: number) => `${Math.round(value * 100)}%`} tickLine={false} axisLine={false} tick={{ fill: '#52515d', fontSize: 11 }} />
                  <Tooltip formatter={(value) => percent(Number(value))} />
                  <Area type="monotone" dataKey="conversion_rate" name="Conversion" stroke="#5b47e0" strokeWidth={2} fill="url(#conversionFill)" />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </section>

          <div className="pi-grid-two">
            <section className="pi-chart-card">
              <div className="pi-section-heading"><div><h3>Conversion funnel</h3><p>Users reaching each step in order, last {dateRangeDays} days</p></div></div>
              <div className="pi-chart pi-funnel-chart">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={displayData.funnel.steps} margin={{ top: 10, right: 14, bottom: 8, left: 8 }}>
                    <CartesianGrid stroke="#e4e2ee" vertical={false} />
                    <XAxis dataKey="event_name" tickFormatter={sentence} interval={0} angle={-20} textAnchor="end" height={70} tickLine={false} axisLine={false} tick={{ fill: '#52515d', fontSize: 11 }} />
                    <YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={{ fill: '#52515d', fontSize: 11 }} />
                    <Tooltip />
                    <Bar dataKey="users" name="Users" fill="#5b47e0" radius={[8, 8, 0, 0]} maxBarSize={44} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </section>

            <section className="pi-chart-card">
              <div className="pi-section-heading">
                <div><h3>Segment comparison</h3><p>Conversion by funnel-entry attributes</p></div>
                <select aria-label="Segment dimension" value={dimension} onChange={(event) => {
                  setError('')
                  setDimension(event.target.value)
                }}>
                  {SEGMENT_DIMENSIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
                </select>
              </div>
              <div className="pi-chart pi-funnel-chart">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={displayData.segments.segments} margin={{ top: 10, right: 12, bottom: 8, left: -12 }}>
                    <CartesianGrid stroke="#e4e2ee" vertical={false} />
                    <XAxis dataKey="segment" tickFormatter={(value: string | null) => sentence(value ?? 'unknown')} tickLine={false} axisLine={false} tick={{ fill: '#52515d', fontSize: 11 }} />
                    <YAxis domain={[0, 1]} tickFormatter={(value: number) => `${Math.round(value * 100)}%`} tickLine={false} axisLine={false} tick={{ fill: '#52515d', fontSize: 11 }} />
                    <Tooltip formatter={(value) => percent(Number(value))} />
                    <Bar dataKey="overall_conversion_rate" name="Conversion" fill="#5b47e0" radius={[8, 8, 0, 0]} maxBarSize={44} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </section>
          </div>

          <div className="pi-grid-two">
            <section className="pi-chart-card">
              <div className="pi-section-heading">
                <div>
                  <h3>Weekly cohorts</h3>
                  <p>Retention by {COHORT_DEFINITIONS.find((item) => item.value === cohortDefinition)?.label.toLowerCase()} week</p>
                </div>
                <select
                  aria-label="Cohort definition"
                  value={cohortDefinition}
                  onChange={(event) => {
                    setError('')
                    setCohortDefinition(event.target.value)
                  }}
                >
                  {COHORT_DEFINITIONS.map((definition) => (
                    <option key={definition.value} value={definition.value}>{definition.label}</option>
                  ))}
                </select>
              </div>
              {displayData.cohorts.cohorts.length === 0 ? (
                <p className="pi-no-data">No {COHORT_DEFINITIONS.find((item) => item.value === cohortDefinition)?.label.toLowerCase()} cohorts in this period.</p>
              ) : (
                <div className="pi-cohort-wrap">
                  <table className="pi-cohort-table">
                    <thead><tr><th>Week</th><th>Users</th>{Array.from({ length: 6 }, (_, index) => <th key={index}>W{index}</th>)}</tr></thead>
                    <tbody>
                      {displayData.cohorts.cohorts.slice(-8).map((cohort) => (
                        <tr key={cohort.cohort_week}>
                          <td>{new Date(cohort.cohort_week).toLocaleDateString(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' })}</td>
                          <td>{cohort.users}</td>
                          {Array.from({ length: 6 }, (_, index) => {
                            const period = cohort.periods.find((item) => item.period_index === index)
                            return <td key={index} className={period ? 'cohort-cell' : 'cohort-cell empty'} title={period ? `${period.active_users} active${period.complete ? '' : ' · partial period'}` : 'Not observed'}>
                              {period ? percent(period.retention_rate) : '—'}
                            </td>
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <section className={anomaly ? 'pi-chart-card pi-anomaly-card detected' : 'pi-chart-card pi-anomaly-card'}>
              <div className="pi-section-heading">
                <div><h3>Anomaly monitor</h3><p>Checkout conversion · 7-day rolling baseline</p></div>
                {anomaly && <AlertTriangle size={18} />}
              </div>
              {anomaly ? (
                <div className="pi-anomaly-content">
                  <span className="pi-anomaly-tag">Observed anomaly · {anomaly.direction}</span>
                  <strong>{percent(anomaly.observed_value)} conversion</strong>
                  <span>Baseline average: {percent(anomaly.baseline_mean)}</span>
                  <p>This deviation is a statistical signal, not confirmation of a product issue or its cause.</p>
                </div>
              ) : (
                <div className="pi-anomaly-content calm">
                  {displayData.anomalies.points.length === 0 ||
                  displayData.anomalies.points.every((point) => point.baseline_mean === null) ? (
                    <span>Not enough daily history for a baseline</span>
                  ) : displayData.anomalies.points[displayData.anomalies.points.length - 1]?.value === null ? (
                    <span>No funnel entrants in the latest day</span>
                  ) : (
                    <span>No anomalies detected</span>
                  )}
                  <p>{displayData.anomalies.interpretation}</p>
                </div>
              )}
            </section>
          </div>

          <section className="pi-chart-card pi-recent-card">
            <div className="pi-section-heading"><div><h3>Recent event activity</h3><p>{displayData.events.total.toLocaleString()} events in the selected period</p></div><ArrowUpRight size={17} /></div>
            {displayData.events.items.length === 0 ? <p className="pi-no-data">No events recorded for this product and date range.</p> : (
              <div className="pi-event-list">
                {displayData.events.items.map((item) => (
                  <div className="pi-event-row" key={item.id}>
                    <span className="pi-event-dot" />
                    <strong>{item.event_name.replaceAll('_', ' ')}</strong>
                    <span>{item.user_id ?? item.anonymous_id ?? 'Anonymous visitor'}</span>
                    <span>{item.device ?? 'Unknown device'}</span>
                    <time>{new Date(item.event_timestamp).toLocaleString()}</time>
                  </div>
                ))}
              </div>
            )}
          </section>
        </>
      ) : (
        <div className="pi-loading">{error ? 'Analytics could not be loaded.' : 'Select a product to load analytics.'}</div>
      )}
    </div>
  )
}

export default ProductIntelligence
