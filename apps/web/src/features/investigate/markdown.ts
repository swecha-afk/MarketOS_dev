import type { Report } from '../../lib/types'

const VERDICT = { supported: 'Supported', contradicted: 'Contradicted', indeterminate: 'Not settled' }

/** A plain-text version of the report for pasting into a ticket or document. */
export function toMarkdown(report: Report): string {
  const lines = [`# ${report.user_input.question}`, '', report.headline ?? '']
  const section = (title: string, items: string[]) => { if (items.length) lines.push('', `## ${title}`, '', ...items) }
  section('What the data shows', (report.claims ?? []).map((claim) => `- ${claim.text} [${claim.evidence_ids.join(', ')}]`))
  section('Possible explanations', (report.hypotheses ?? []).map((item) => `- **${VERDICT[item.verdict]}:** ${item.hypothesis}`))
  section('Next steps', (report.next_steps ?? []).map((item) => `- ${item}`))
  section('What customers said', (report.citations ?? []).map((item) => `- “${item.text}” (${item.source}, ${item.submitted_at.slice(0, 10)}${item.is_synthetic ? ', synthetic' : ''})`))
  section('Evidence', report.evidence.map((item) => `- ${item.id ?? ''} ${item.label} (${item.source})`))
  section('Limits', report.limitations.map((item) => `- ${item}`))
  return `${lines.join('\n')}\n`
}
