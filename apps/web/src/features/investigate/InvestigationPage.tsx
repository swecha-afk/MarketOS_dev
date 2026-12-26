import { useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { ErrorNote, Loading } from '../../components/ui'
import { useApi } from '../../components/useApi'
import { apiRequest } from '../../lib/api'
import type { Report } from '../../lib/types'
import { ReportView } from './ReportView'

export default function InvestigationPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const handedOver = (useLocation().state as { report?: Report } | null)?.report
  const fresh = handedOver?.id === id ? handedOver : null
  const { data, error } = useApi<Report>(fresh ? null : `/investigations/${id}`)
  const [note, setNote] = useState('')
  const report = fresh ?? data

  async function rerun() {
    const result = await apiRequest<Report>(`/investigations/${id}/rerun`, { method: 'POST' })
    setNote('This is a new run on current data. The earlier report is still in the history.')
    navigate(`/investigations/${result.id}`, { state: { report: result } })
  }

  async function remove() {
    await apiRequest(`/investigations/${id}`, { method: 'DELETE' })
    navigate('/history')
  }

  return (
    <div className="page">
      <p className="back"><Link to="/">Ask another question</Link> <Link to="/history">History</Link></p>
      <ErrorNote>{error}</ErrorNote>
      {note && <p className="notice" role="status">{note}</p>}
      {report ? <ReportView key={report.id} report={report} onRerun={rerun} onDelete={remove} /> : !error && <Loading>Loading the report…</Loading>}
    </div>
  )
}
