import { ArrowRight } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ErrorNote, NoProduct, PageSkeleton } from '../../components/ui'
import { useApi } from '../../components/useApi'
import { day, number, percent, points } from '../../lib/format'
import { useProducts } from '../../products/product-context'

interface Metric { key: string; label: string; kind: 'count' | 'rate'; good: 'up' | 'down'; value: number | null; previous: number | null; detail: string; significant: boolean | null }
interface OverviewData {
  has_data: boolean
  compared_days: number
  metrics: Metric[]
  daily: Array<{ day: string; active_users: number; purchasers: number; payment_failures: number }>
  deployments: Array<{ version: string; name: string; deployed_at: string }>
  findings: Array<{ severity: 'high' | 'medium'; title: string; text: string; question: string }>
}

const AXIS = { fontSize: 12, fill: '#52515d' }

function change(metric: Metric) {
  if (metric.value === null || metric.previous === null) return 'No earlier data'
  const difference = metric.value - metric.previous
  if (metric.kind === 'rate') return `${points(difference)} on the week before${metric.significant === false ? ', within normal variation' : ''}`
  if (difference === 0) return 'Same as the week before'
  return `${difference > 0 ? '+' : '−'}${number(Math.abs(difference))} on the week before`
}

export default function Overview() {
  const { products, productId, loading } = useProducts()
  const navigate = useNavigate()
  const { data, error } = useApi<OverviewData>(productId ? `/overview?product_id=${encodeURIComponent(productId)}` : null)
  if (!loading && products.length === 0) return <div className="page"><NoProduct /></div>
  if (error) return <div className="page"><ErrorNote>{error}</ErrorNote></div>
  if (!data) return <PageSkeleton>Loading the overview…</PageSkeleton>
  if (!data.has_data) return <div className="page"><p className="quiet">This product has no events yet. Add some under Data.</p></div>

  return (
    <div className="page">
      <h3 className="block-title">Last {data.compared_days} days</h3>
      <div className="tiles">{data.metrics.map((metric) => (
        <article key={metric.key}><span>{metric.label}</span>
          <strong>{metric.value === null ? '–' : metric.kind === 'rate' ? percent(metric.value) : number(metric.value)}</strong>
          <small>{metric.detail}</small><small>{change(metric)}</small>
          <MiniChart metric={metric} daily={data.daily} /></article>
      ))}</div>
      {data.findings.length > 0 && <Findings items={data.findings} onInvestigate={(question) => navigate('/', { state: { question } })} />}
      <div className="chart-pair">
        <DailyLine title="Active users a day" name="Users" field="active_users" data={data} />
        <DailyLine title="Users with a failed payment a day" name="Users" field="payment_failures" data={data} />
      </div>
      <p className="section-note">Dashed lines mark production deployments. Today is left out until it is complete.</p>
    </div>
  )
}

/** Daily bars where there is a daily series, otherwise the two weeks side by side. */
function MiniChart({ metric, daily }: { metric: Metric; daily: OverviewData['daily'] }) {
  const series = metric.key === 'active_users'
    ? daily.slice(0, -1).slice(-7).map((item) => ({ label: day(item.day, { weekday: 'narrow' }), key: item.day, value: item.active_users }))
    : metric.value === null || metric.previous === null ? []
      : [{ label: 'Before', key: 'before', value: metric.previous }, { label: 'Now', key: 'now', value: metric.value }]
  const peak = Math.max(...series.map((item) => item.value), 0)
  if (peak === 0) return null
  return (
    <div className={series.length === 2 ? 'mini two' : 'mini'} aria-hidden="true">{series.map((item) => (
      <div key={item.key}><i style={{ height: `${Math.max(4, item.value / peak * 58)}px` }} />{item.label}</div>
    ))}</div>
  )
}

function Findings({ items, onInvestigate }: { items: OverviewData['findings']; onInvestigate: (question: string) => void }) {
  const [chosen, setChosen] = useState(0)
  const current = items[chosen] ?? items[0]
  return (
    <section className="findings" aria-label="Worth a look">
      <div className="findings-list"><h3>Worth a look</h3>
        {items.map((item, index) => (
          <button key={item.title} aria-pressed={item === current} onClick={() => setChosen(index)}>
            <span>{item.title}</span><small>{item.severity === 'high' ? 'Urgent' : 'Check'}</small>
          </button>
        ))}
      </div>
      <article>
        <h4>{current.title}</h4>
        <p>{current.text}</p>
        <button onClick={() => onInvestigate(current.question)}>Investigate <ArrowRight size={16} aria-hidden="true" /></button>
      </article>
    </section>
  )
}

function DailyLine({ title, name, field, data }: { title: string; name: string; field: 'active_users' | 'payment_failures'; data: OverviewData }) {
  return (
    <figure className="chart card"><figcaption>{title}</figcaption>
      <ResponsiveContainer width="100%" height={230}>
        <LineChart data={data.daily.slice(0, -1)} margin={{ top: 20, right: 14, left: 0, bottom: 0 }}>
          <CartesianGrid vertical={false} stroke="#e4e2ee" />
          <XAxis dataKey="day" tickFormatter={(item: string) => day(item)} tick={AXIS} tickLine={false} axisLine={{ stroke: '#d9d9de' }} minTickGap={34} />
          <YAxis tick={AXIS} tickLine={false} axisLine={false} width={40} allowDecimals={false} />
          <Tooltip labelFormatter={(item) => day(String(item), { weekday: 'short', month: 'short', day: 'numeric' })} formatter={(item) => [number(Number(item)), name]} />
          {data.deployments.map((item, index) => (
            <ReferenceLine key={item.version} x={item.deployed_at.slice(0, 10)} stroke="#17171a" strokeDasharray="4 3"
              label={(props: { viewBox?: { x?: number; y?: number } }) => (
                <text x={(props.viewBox?.x ?? 0) + (index % 2 ? 4 : -4)} y={(props.viewBox?.y ?? 0) + 10} textAnchor={index % 2 ? 'start' : 'end'} fill="#17171a" fontSize={11}>{item.version}</text>
              )} />
          ))}
          <Line dataKey={field} stroke="#5b47e0" strokeWidth={2.5} dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </figure>
  )
}
