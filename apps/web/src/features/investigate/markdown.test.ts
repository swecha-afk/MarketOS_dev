import { expect, it } from 'vitest'
import { toMarkdown } from './markdown'
import { report } from './report.fixture'

it('keeps evidence references, verdicts and synthetic labels in the copied report', () => {
  const text = toMarkdown(report)
  expect(text).toContain('# Why did checkout conversion decrease?')
  expect(text).toContain('- The payment step lost the most users. [E2]')
  expect(text).toContain('**Supported:** The 2.9.0 release lowered conversion.')
  expect(text).toContain('2026-12-15, synthetic')
  expect(text).toContain('- Timing alone does not prove cause.')
})
