import {
  Area, AreaChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { day, number, percent, points, pValue, sentence, words } from '../../lib/format'
import type { Evidence } from '../../lib/types'

interface Side { entered_users: number; converted_users: number; conversion_rate: number }
interface Compared { before: Side; after: Side; absolute_change: number; p_value: number; adjusted_p_value?: number; statistically_significant: boolean }

const AXIS = { fontSize: 12, fill: '#52515d' }
const SERIES = '#5b47e0'
const MARKER = '#17171a'

export function RateBar({ rate, muted }: { rate: number; muted?: boolean }) {
  return <span className="rate-bar" aria-hidden="true"><i className={muted ? 'muted' : ''} style={{ width: `${Math.max(1, rate * 100)}%` }} /></span>
}

function Comparison({ value }: { value: Compared }) {
  if (value.before.conversion_rate === undefined || value.after.conversion_rate === undefined) return <p>Not enough users to compare.</p>
  return (
    <dl className="compare">
      <div><dt>Before</dt><dd>{percent(value.before.conversion_rate)}</dd><RateBar rate={value.before.conversion_rate} muted /><span>{number(value.before.converted_users)} of {number(value.before.entered_users)} users</span></div>
      <div><dt>After</dt><dd>{percent(value.after.conversion_rate)}</dd><RateBar rate={value.after.conversion_rate} /><span>{number(value.after.converted_users)} of {number(value.after.entered_users)} users</span></div>
      <div><dt>Change</dt><dd>{points(value.absolute_change)}</dd><span>{pValue(value.p_value)}{value.statistically_significant ? '' : ', not significant'}</span></div>
    </dl>
  )
}

function DailyChart({ value }: { value: Record<string, unknown> }) {
  const daily = (value.daily as Array<{ day: string; conversion_rate: number | null; entered_users: number }>) ?? []
  if (daily.length < 3) return null
  const boundary = String(value.boundary ?? '').slice(0, 10)
  const version = value.version ? String(value.version) : null
  return (
    <figure className="chart">
      <figcaption>Daily conversion rate{version ? `. The line marks the ${version} deployment.` : boundary ? '. The line marks the start of the second period.' : ''}</figcaption>
      <ResponsiveContainer width="100%" height={220}>
        <LineChart data={daily} margin={{ top: 18, right: 12, left: 0, bottom: 0 }}>
          <CartesianGrid vertical={false} stroke="#e4e2ee" />
          <XAxis dataKey="day" tickFormatter={(item: string) => day(item)} tick={AXIS} tickLine={false} axisLine={{ stroke: '#d9d9de' }} minTickGap={30} />
          <YAxis tickFormatter={(item: number) => percent(item, 0)} tick={AXIS} tickLine={false} axisLine={false} width={44} />
          <Tooltip
            labelFormatter={(item) => day(String(item), { weekday: 'short', month: 'short', day: 'numeric' })}
            formatter={(item, _name, entry) => [`${percent(Number(item))} of ${number((entry.payload as { entered_users: number }).entered_users)} users`, 'Converted']}
          />
          {daily.some((item) => item.day === boundary) && (
            <ReferenceLine x={boundary} stroke={MARKER} strokeDasharray="4 3" label={{ value: version ?? 'Change', position: 'top', fill: MARKER, fontSize: 12 }} />
          )}
          <Line dataKey="conversion_rate" stroke={SERIES} strokeWidth={2} dot={false} activeDot={{ r: 4 }} connectNulls isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </figure>
  )
}

function Steps({ value }: { value: Record<string, unknown> }) {
  const steps = value.steps as Array<Compared & { from_step: string; to_step: string }>
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Step</th><th className="num">Before</th><th className="num">After</th><th className="num">Change</th><th>Adjusted p</th></tr></thead>
      <tbody>{steps.map((step) => (
        <tr key={step.to_step} className={step.statistically_significant ? 'flag' : ''}>
          <td>{sentence(step.from_step)} → {words(step.to_step)}</td>
          <td className="num">{percent(step.before.conversion_rate)}</td><td className="num">{percent(step.after.conversion_rate)}</td>
          <td className="num">{points(step.absolute_change)}</td><td>{pValue(step.adjusted_p_value ?? step.p_value).replace('p ', '').replace('= ', '')}</td>
        </tr>
      ))}</tbody>
    </table></div>
  )
}

function Segments({ value }: { value: Record<string, unknown> }) {
  const rows = value.segments as Array<Record<string, number | string | boolean>>
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Group</th><th className="num">Before</th><th className="num">After</th><th className="num">Against the rest</th><th>Adjusted p</th></tr></thead>
      <tbody>{rows.map((row) => (
        <tr key={`${row.dimension}-${row.value}`} className={row.statistically_significant ? 'flag' : ''}>
          <td>{sentence(String(row.dimension))}: {words(String(row.value ?? 'unknown'))}</td>
          <td className="num">{percent(Number(row.before_rate))}</td><td className="num">{percent(Number(row.after_rate))}</td>
          <td className="num">{points(Number(row.versus_rest))}</td><td>{pValue(Number(row.adjusted_p_value)).replace('p ', '').replace('= ', '')}</td>
        </tr>
      ))}</tbody>
    </table></div>
  )
}

function Bars({ rows, detail }: { rows: Array<{ name: string; value: number; text: string }>; detail: string }) {
  const largest = Math.max(...rows.map((row) => row.value), 1)
  return (
    <div className="bars" role="table" aria-label={detail}>
      {rows.map((row) => (
        <div role="row" key={row.name}><span role="cell">{sentence(row.name)}</span><RateBar rate={row.value / largest} /><b role="cell">{row.text}</b></div>
      ))}
    </div>
  )
}

function Anomaly({ value }: { value: Record<string, unknown> }) {
  const rows = value.points as Array<{ day: string; value: number; baseline_mean: number | null; is_anomaly: boolean }>
  const near = (value.deployments_within_two_days_before as Array<{ version: string; release_name: string; deployed_at: string; anomaly_day: string }>) ?? []
  return (
    <figure className="chart">
      <figcaption>Daily {words(String(value.event_name))} events. Dashed lines mark deployments just before an unusual day.</figcaption>
      <ResponsiveContainer width="100%" height={220}>
        <AreaChart data={rows} margin={{ top: 18, right: 12, left: 0, bottom: 0 }}>
          <CartesianGrid vertical={false} stroke="#e4e2ee" />
          <XAxis dataKey="day" tickFormatter={(item: string) => day(item)} tick={AXIS} tickLine={false} axisLine={{ stroke: '#d9d9de' }} minTickGap={30} />
          <YAxis tick={AXIS} tickLine={false} axisLine={false} width={44} allowDecimals={false} />
          <Tooltip
            labelFormatter={(item) => day(String(item), { weekday: 'short', month: 'short', day: 'numeric' })}
            formatter={(item, _name, entry) => {
              const row = entry.payload as { baseline_mean: number | null }
              return [`${number(Number(item))}${row.baseline_mean === null ? '' : ` (usually ${row.baseline_mean.toFixed(1)})`}`, 'Events']
            }}
          />
          {[...new Map(near.map((item) => [item.deployed_at.slice(0, 10), item])).entries()].map(([deployed, item]) => (
            <ReferenceLine key={deployed} x={deployed} stroke={MARKER} strokeDasharray="4 3" label={{ value: item.version, position: 'top', fill: MARKER, fontSize: 12 }} />
          ))}
          <Area dataKey="value" stroke={SERIES} strokeWidth={2} fill={SERIES} fillOpacity={0.1} isAnimationActive={false}
            dot={(props: { cx?: number; cy?: number; index?: number; payload?: { is_anomaly: boolean } }) => (
              <circle key={props.index} cx={props.cx} cy={props.cy} r={props.payload?.is_anomaly ? 5 : 0} fill={MARKER} stroke="#fff" strokeWidth={2} />
            )} />
        </AreaChart>
      </ResponsiveContainer>
    </figure>
  )
}

function Retention({ value }: { value: Record<string, unknown> }) {
  if (value.segments) {
    const rows = (value.segments as Array<{ segment: string; reliable: boolean; change: number | null; statistically_significant?: boolean
      earlier: { users: number; rate: number | null }; recent: { users: number; rate: number | null } }>)
    return (
      <div className="table-wrap"><table>
        <thead><tr><th>Group</th><th className="num">Earlier users</th><th className="num">Recent users</th><th className="num">Change</th><th>Result</th></tr></thead>
        <tbody>{rows.map((row) => (
          <tr key={row.segment} className={row.statistically_significant ? 'flag' : ''}>
            <td>{sentence(row.segment)}</td>
            <td className="num">{percent(row.earlier.rate)} <small>of {number(row.earlier.users)}</small></td>
            <td className="num">{percent(row.recent.rate)} <small>of {number(row.recent.users)}</small></td>
            <td className="num">{row.change === null ? '–' : points(row.change)}</td>
            <td>{!row.reliable ? 'Too few users' : row.statistically_significant ? 'Reliable change' : 'No clear change'}</td>
          </tr>
        ))}</tbody>
      </table></div>
    )
  }
  const cohorts = (value.cohorts as Array<{ cohort_week: string; users: number; periods: Array<{ period_index: number; retention_rate: number; complete: boolean }> }>) ?? []
  const width = Math.max(0, ...cohorts.map((cohort) => cohort.periods.length))
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Week of</th><th className="num">Users</th>{Array.from({ length: width }, (_, index) => <th className="num" key={index}>Week {index}</th>)}</tr></thead>
      <tbody>{cohorts.map((cohort) => (
        <tr key={cohort.cohort_week}><td>{day(cohort.cohort_week)}</td><td className="num">{number(cohort.users)}</td>
          {Array.from({ length: width }, (_, index) => {
            const period = cohort.periods[index]
            return <td className="num" key={index}>{period?.complete ? percent(period.retention_rate, 0) : '–'}</td>
          })}</tr>
      ))}</tbody>
    </table></div>
  )
}

function Plain({ value }: { value: Record<string, unknown> }) {
  const rows = Object.entries(value).filter(([, item]) => ['string', 'number', 'boolean'].includes(typeof item)).slice(0, 10)
  if (rows.length === 0) return null
  return (
    <dl className="facts">{rows.map(([name, item]) => (
      <div key={name}><dt>{sentence(name)}</dt><dd>{
        typeof item === 'number' ? (/(rate|share)$|^share|^entry_volume/.test(name) ? percent(item) : /(change|effect|uplift)$/.test(name) ? points(item) : Number.isInteger(item) ? number(item) : item.toPrecision(3))
          : typeof item === 'boolean' ? (item ? 'Yes' : 'No')
            : /^\d{4}-\d{2}-\d{2}T/.test(String(item)) ? day(String(item), { month: 'short', day: 'numeric', year: 'numeric' }) : words(String(item))
      }</dd></div>
    ))}</dl>
  )
}

function Body({ item }: { item: Evidence }) {
  const { value } = item
  if (item.metric === 'step_conversion') return <Steps value={value} />
  if (item.metric === 'segment_scan') return <Segments value={value} />
  if (item.metric === 'cohort_retention') return <Retention value={value} />
  if (item.metric === 'anomaly_activity' && value.points) return <Anomaly value={value} />
  if (item.metric === 'negative_feedback_volume' && value.by_feature) {
    const rows = (value.by_feature as Array<{ name: string; negative: number; total: number }>).filter((row) => row.negative > 0)
    return <Bars detail="Negative feedback by product area" rows={rows.map((row) => ({ name: row.name, value: row.negative, text: `${row.negative} of ${row.total}` }))} />
  }
  if (item.metric === 'experiment_uplift') return <ExperimentTable value={value} />
  if (item.metric === 'difference_in_differences') {
    const interval = value.confidence_interval_95 as { lower: number; upper: number } | undefined
    if (typeof value.estimate !== 'number' || !interval) return <Plain value={value} />
    return (
      <dl className="facts">
        <div><dt>This group</dt><dd>{points(Number(value.affected_change))}</dd></div>
        <div><dt>Everyone else</dt><dd>{points(Number(value.comparison_change))}</dd></div>
        <div><dt>Difference</dt><dd>{points(value.estimate)} ({pValue(Number(value.p_value))})</dd></div>
        <div><dt>95% interval</dt><dd>{points(interval.lower)} to {points(interval.upper)}</dd></div>
      </dl>
    )
  }
  if (item.metric === 'release_context') {
    const pulls = (value.pull_requests as Array<{ number: number; title: string }>) ?? []
    return <ul className="plain-list">{pulls.map((pull) => <li key={pull.number}>#{pull.number} {pull.title}</li>)}</ul>
  }
  if (item.metric === 'overlapping_experiments' && Array.isArray(value.experiments)) {
    const rows = value.experiments as Array<{ experiment_key: string; name: string; status: string; started_at: string }>
    return <ul className="plain-list">{rows.map((row) => <li key={row.experiment_key}>{row.name}, {row.status}, started {day(row.started_at)}</li>)}</ul>
  }
  const before = value.before as Record<string, number> | undefined
  if (item.metric === 'related_negative_feedback' && before) {
    const after = value.after as Record<string, number>
    return <p>{before.related_negative} of {before.total_records} feedback records before the change, {after.related_negative} of {after.total_records} after ({pValue(Number(value.p_value))}).</p>
  }
  if (before?.entered_users !== undefined && 'absolute_change' in value) {
    return <><Comparison value={value as unknown as Compared} /><DailyChart value={value} /></>
  }
  return <Plain value={value} />
}

export function ExperimentTable({ value }: { value: Record<string, unknown> }) {
  const arms = (value.comparisons as Array<{ arm: string; participants: number; conversions: number; treatment_rate: number; absolute_uplift: number
    confidence_interval_95: { lower: number; upper: number }; adjusted_p_value: number; statistically_significant: boolean }>) ?? []
  return (
    <>
      <div className="table-wrap"><table>
        <thead><tr><th>Arm</th><th className="num">Users</th><th className="num">Rate</th><th className="num">Against control</th><th>95% interval</th><th>Adjusted p</th></tr></thead>
        <tbody>
          <tr><td>{sentence(String(value.control_arm))}</td><td className="num">{number(Number(value.control_participants))}</td><td className="num">{percent(Number(value.control_rate))}</td><td className="num">–</td><td>–</td><td>–</td></tr>
          {arms.map((arm) => (
            <tr key={arm.arm} className={arm.statistically_significant ? 'flag' : ''}>
              <td>{sentence(arm.arm)}</td><td className="num">{number(arm.participants)}</td><td className="num">{percent(arm.treatment_rate)}</td>
              <td className="num">{points(arm.absolute_uplift)}</td>
              <td>{points(arm.confidence_interval_95.lower)} to {points(arm.confidence_interval_95.upper)}</td>
              <td>{pValue(arm.adjusted_p_value).replace('p ', '').replace('= ', '')}</td>
            </tr>
          ))}
        </tbody>
      </table></div>
      {typeof value.interpretation === 'string' && <p>{value.interpretation}</p>}
    </>
  )
}

/** Funnel rates for the groups of one breakdown, shown as a single chart instead of one card per group. */
export function SegmentConversion({ items }: { items: Evidence[] }) {
  const rows = items.map((item) => item.value as { segment: string | null; entered_users: number; converted_users: number; conversion_rate: number })
    .sort((left, right) => right.entered_users - left.entered_users)
  const dimension = String(items[0].value.dimension ?? 'group')
  return (
    <div className="bars wide" role="table" aria-label={`Conversion by ${words(dimension)}`}>
      {rows.map((row) => (
        <div role="row" key={row.segment ?? 'unknown'}>
          <span role="cell">{sentence(row.segment ?? 'unknown')}</span><RateBar rate={row.conversion_rate ?? 0} />
          <b role="cell">{percent(row.conversion_rate)} <small>of {number(row.entered_users)} users</small></b>
        </div>
      ))}
    </div>
  )
}

export function EvidenceCard({ item, highlighted }: { item: Evidence; highlighted?: boolean }) {
  return (
    <article className={highlighted ? 'evidence-card highlighted' : 'evidence-card'} id={item.id ? `evidence-${item.id}` : undefined} tabIndex={-1}>
      <header><h4>{item.id && <span className="evidence-id">{item.id}</span>}{item.label}</h4></header>
      {item.status === 'insufficient_evidence' ? <p>No matching data.</p> : <Body item={item} />}
      <details>
        <summary>How this was measured</summary>
        <pre>{JSON.stringify({ definition: item.definition, value: item.value }, null, 2)}</pre>
        {item.reference_ids.length > 0 && <p>Source records: {item.reference_ids.join(', ')}</p>}
      </details>
    </article>
  )
}
