import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { report } from './features/investigate/report.fixture'
import { setCsrfToken } from './lib/api'

const userPayload = {
  id: 'user-1',
  email: 'analyst@shopease.demo',
  full_name: 'Demo Analyst',
  is_active: true,
  created_at: '2026-12-23T12:00:00Z',
}
const authPayload = {
  token_type: 'bearer',
  user: userPayload,
  workspace: { id: 'workspace-1', name: 'ShopEase', slug: 'shopease' },
  csrf_token: 'csrf-token',
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const PRODUCT = { id: 'product-1', name: 'ShopEase Store', slug: 'store' }

type Handler = (url: string, init?: RequestInit) => Response | undefined

/** Answer the requests every signed-in page makes, plus the ones a test adds. Anything else fails the test. */
function mockApi(handler: Handler = () => undefined, signedIn = true) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const answer = handler(url, init)
    if (answer) return answer
    if (url.endsWith('/auth/csrf')) return jsonResponse({ csrf_token: 'csrf-token' })
    if (url.endsWith('/auth/me')) return signedIn ? jsonResponse(userPayload) : jsonResponse({ detail: 'Not authenticated' }, 401)
    if (url.endsWith('/config')) return jsonResponse({ demo_mode: false, interpreter: 'built-in rules' })
    if (url.endsWith('/products')) return jsonResponse([PRODUCT])
    if (url.includes('/overview?')) return jsonResponse({ has_data: false, questions: [] })
    throw new Error(`Unexpected request: ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('authentication routes', () => {
  beforeEach(() => {
    window.history.replaceState({}, '', '/login')
  })

  afterEach(() => {
    cleanup()
    setCsrfToken(null)
    vi.unstubAllGlobals()
  })

  it('registers, protects the app, and logs out', async () => {
    const fetchMock = mockApi((url) => {
      if (url.endsWith('/auth/register')) return jsonResponse(authPayload, 201)
      if (url.endsWith('/auth/logout')) return new Response(null, { status: 204 })
      return undefined
    }, false)
    const user = userEvent.setup()
    render(<App />)

    await user.click(await screen.findByRole('link', { name: 'Create an account' }))
    await user.type(screen.getByLabelText('Full name'), 'Demo Analyst')
    await user.type(screen.getByLabelText('Workspace name'), 'ShopEase')
    await user.type(screen.getByLabelText('Email address'), 'analyst@shopease.demo')
    await user.type(screen.getByLabelText('Password'), 'password123')
    await user.click(screen.getByRole('button', { name: 'Create account' }))

    expect(await screen.findByText('What changed, and why?')).toBeInTheDocument()
    const registrationCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/auth/register'))
    const registrationHeaders = new Headers(registrationCall?.[1]?.headers)
    expect(registrationCall?.[1]?.credentials).toBe('include')
    expect(registrationHeaders.get('X-MarketOS-Cookie-Auth')).toBe('true')
    expect(registrationHeaders.get('X-MarketOS-CSRF-Token')).toBe('csrf-token')
    expect(registrationHeaders.has('Authorization')).toBe(false)

    await user.click(screen.getByRole('button', { name: /sign out/i }))
    expect(await screen.findByRole('heading', { name: 'Sign in to MarketOS' })).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/auth/logout'),
      expect.objectContaining({ method: 'POST', credentials: 'include' }),
    )
  })

  it('logs in with a valid account', async () => {
    mockApi((url) => {
      if (url.endsWith('/auth/login')) return jsonResponse(authPayload)
      return undefined
    }, false)
    const user = userEvent.setup()
    render(<App />)

    await user.type(await screen.findByLabelText('Email address'), 'analyst@shopease.demo')
    await user.type(screen.getByLabelText('Password'), 'password123')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('What changed, and why?')).toBeInTheDocument()
  })

  it('restores a valid cookie session on page load', async () => {
    window.history.replaceState({}, '', '/')
    const fetchMock = mockApi()
    render(<App />)

    expect(await screen.findByText('What changed, and why?')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/auth/me'),
      expect.objectContaining({ credentials: 'include' }),
    )
  })

  it('renders Product Intelligence values returned by the analytics APIs', async () => {
    window.history.replaceState({}, '', '/')
    const fetchMock = mockApi((url) => {
      if (url.endsWith('/products')) return jsonResponse([{ id: 'product-1', name: 'ShopEase Store', slug: 'store' }])
      if (url.includes('/events?')) return jsonResponse({ items: [], total: 42, limit: 8, offset: 0 })
      if (url.endsWith('/analytics/funnel')) {
        return jsonResponse({
          steps: [{ event_name: 'app_opened', users: 21, conversion_from_previous: null, dropoff_users: null, dropoff_rate: null }],
          entered_users: 21,
          converted_users: 7,
          overall_conversion_rate: 1 / 3,
        })
      }
      if (url.endsWith('/analytics/trends')) return jsonResponse({ points: [] })
      if (url.endsWith('/analytics/segments')) return jsonResponse({ segments: [] })
      if (url.endsWith('/analytics/cohorts')) return jsonResponse({ cohorts: [] })
      if (url.endsWith('/analytics/anomalies')) {
        return jsonResponse({
          metric: 'funnel_conversion',
          steps: ['app_opened', 'payment_completed'],
          points: [],
          anomalies: [],
          interpretation: 'No anomalies.',
        })
      }
      return undefined
    })
    const user = userEvent.setup()
    render(<App />)

    await user.click(await screen.findByRole('link', { name: 'Product Intelligence' }))
    expect(await screen.findByRole('heading', { name: 'Product performance' })).toBeInTheDocument()
    expect(await screen.findByText('42')).toBeInTheDocument()
    expect(screen.getByText('33.3%')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/analytics/funnel'),
      expect.objectContaining({ method: 'POST', credentials: 'include' }),
    )

    await user.selectOptions(screen.getByLabelText('Date range'), '7')
    await waitFor(() => {
      const call = fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/analytics/funnel')).at(-1)
      expect(call).toBeDefined()
    })
    const funnelCall = fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/analytics/funnel')).at(-1)
    const funnelBody = JSON.parse(String(funnelCall?.[1]?.body)) as { start_at: string; end_at: string }
    const endDay = `${funnelBody.end_at.slice(0, 10)}T00:00:00.000Z`
    expect((Date.parse(endDay) - Date.parse(funnelBody.start_at)) / 86_400_000).toBe(6)

    await user.selectOptions(screen.getByLabelText('Cohort definition'), 'registration')
    await waitFor(() => {
      const call = fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/analytics/cohorts')).at(-1)
      expect(JSON.parse(String(call?.[1]?.body)).cohort_definition).toBe('registration')
    })
  })

  it('renders Release Intelligence from real API responses', async () => {
    window.history.replaceState({}, '', '/')
    mockApi((url) => {
      if (url.endsWith('/products')) {
        return jsonResponse([{ id: 'product-1', name: 'ShopEase Store', slug: 'store' }])
      }
      if (url.includes('/releases?')) {
        return jsonResponse([{
          id: 'release-1',
          name: 'Checkout Release',
          version: '2.4.0',
          description: 'Checkout handoff update.',
          status: 'deployed',
          released_at: '2026-12-15T12:00:00Z',
        }])
      }
      if (url.endsWith('/releases/release-1')) {
        return jsonResponse({
          id: 'release-1',
          name: 'Checkout Release',
          version: '2.4.0',
          description: 'Checkout handoff update.',
          status: 'deployed',
          released_at: '2026-12-15T12:00:00Z',
          pull_requests: [{ id: 'pr-1', number: 42, title: 'Improve checkout', description: '', status: 'merged', author: 'engineer-1', labels: ['checkout'], affected_platforms: ['android'] }],
          features: [{ id: 'feature-1', key: 'checkout', name: 'Checkout', area: 'Checkout', owner: 'checkout-team', affected_platforms: ['android'] }],
          deployments: [{ id: 'deploy-1', environment: 'production', status: 'succeeded', deployed_at: '2026-12-15T12:00:00Z', commit_sha: 'abcdef123456' }],
        })
      }
      if (url.endsWith('/releases/release-1/impact')) {
        return jsonResponse({
          release_id: 'release-1',
          release_name: 'Checkout Release',
          release_version: '2.4.0',
          deployment_environment: 'production',
          deployment_at: '2026-12-15T12:00:00Z',
          before: { start_at: '2026-12-01T12:00:00Z', end_at: '2026-12-15T12:00:00Z', entered_users: 56, converted_users: 28, conversion_rate: 0.5 },
          after: { start_at: '2026-12-15T12:00:00Z', end_at: '2026-12-29T12:00:00Z', entered_users: 40, converted_users: 12, conversion_rate: 0.3 },
          absolute_change: -0.2,
          relative_change: -0.4,
          related_pull_requests: [],
          related_features: [{ id: 'feature-1', key: 'checkout', name: 'Checkout', area: 'Checkout', owner: 'checkout-team', affected_platforms: ['android'] }],
          segment_before: [],
          segment_after: [],
          evidence: 'Temporal association only: the observed difference does not establish causation.',
        })
      }
      return undefined
    })
    const user = userEvent.setup()
    render(<App />)

    await user.click(await screen.findByRole('link', { name: 'Releases' }))
    expect(await screen.findByRole('heading', { name: 'Release timeline' })).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: /Checkout Release/i }))
    expect(await screen.findByRole('heading', { name: 'Checkout Release' })).toBeInTheDocument()
    expect(await screen.findByText('#42 Improve checkout')).toBeInTheDocument()
    expect(screen.getByText(/Temporal association only/i)).toBeInTheDocument()
  })

  it('returns to login when a protected API request reports an expired session', async () => {
    window.history.replaceState({}, '', '/')
    mockApi((url) => {
      if (url.endsWith('/products')) return jsonResponse({ detail: 'Not authenticated' }, 401)
      return undefined
    })
    const user = userEvent.setup()
    render(<App />)

    await user.click(await screen.findByRole('link', { name: 'Product Intelligence' }))
    expect(await screen.findByRole('heading', { name: 'Sign in to MarketOS' })).toBeInTheDocument()
  })

  it('rejects invalid credentials with a readable error', async () => {
    mockApi((url) => {
      if (url.endsWith('/auth/login')) return jsonResponse({ detail: 'Invalid credentials' }, 401)
      if (url.endsWith('/auth/logout')) return new Response(null, { status: 204 })
      return undefined
    }, false)
    const user = userEvent.setup()
    render(<App />)

    await user.type(await screen.findByLabelText('Email address'), 'analyst@shopease.demo')
    await user.type(screen.getByLabelText('Password'), 'incorrect-pass')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Invalid credentials'))
    expect(screen.queryByText('What changed, and why?')).not.toBeInTheDocument()
  })

  it('does not present evidence when interpretation is unavailable', async () => {
    window.history.replaceState({}, '', '/')
    mockApi((url) => {
      if (url.endsWith('/products')) return jsonResponse([PRODUCT])
      if (url.endsWith('/investigations/run')) {
        return jsonResponse({ detail: 'Gemini is not configured. Set GEMINI_API_KEY.' }, 503)
      }
      return undefined
    })
    const user = userEvent.setup()
    render(<App />)

    await user.type(
      await screen.findByPlaceholderText('Why did checkout conversion decrease after the latest release?'),
      'Investigate feedback for checkout',
    )
    await user.click(screen.getByRole('button', { name: 'Investigate' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Gemini is not configured')
    expect(screen.queryByRole('heading', { name: 'Evidence' })).not.toBeInTheDocument()
  })

  it('shows an answer with its explanations, evidence and scope', async () => {
    window.history.replaceState({}, '', '/')
    const fetchMock = mockApi((url, init) => {
      if (url.endsWith('/investigations/run')) return jsonResponse(report)
      if (url.endsWith('/investigations/inv-1') && init?.method === 'PATCH') return jsonResponse({ ...report, rating: 'useful' })
      return undefined
    })
    const user = userEvent.setup()
    render(<App />)

    await user.type(await screen.findByLabelText('Your question'), 'Why did checkout conversion decrease?')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Investigate' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Investigate' }))

    expect(await screen.findByRole('heading', { name: report.headline! })).toBeInTheDocument()
    expect(window.location.pathname).toBe('/investigations/inv-1')
    expect(screen.getByText('Dec 1–Dec 10 with Dec 10–Dec 20')).toBeInTheDocument()
    const verdicts = screen.getAllByText(/^(Supported|Contradicted)$/).map((item) => item.textContent?.trim())
    expect(verdicts).toEqual(['Supported', 'Contradicted'])
    expect(screen.getByText('iOS did not change.')).toBeInTheDocument()
    expect(screen.getByText(/App store, Dec 15, synthetic/)).toBeInTheDocument()

    await user.click(screen.getAllByRole('button', { name: 'Show evidence E2' })[0])
    expect(document.activeElement).toHaveAttribute('id', 'evidence-E2')

    await user.click(screen.getByRole('button', { name: 'Useful' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Useful' })).toHaveAttribute('aria-pressed', 'true'))

    const run = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/investigations/run'))
    expect(JSON.parse(String(run?.[1]?.body))).toEqual({ product_id: 'product-1', question: 'Why did checkout conversion decrease?' })
  })

  it('asks for more detail instead of showing an answer', async () => {
    window.history.replaceState({}, '', '/')
    mockApi((url) => url.endsWith('/investigations/run')
      ? jsonResponse({ ...report, id: 'inv-2', status: 'clarification_required', headline: null, interpretation: null, evidence: [], claims: [], hypotheses: [], citations: [], conflicts: [], next_steps: [], trace: [], sufficiency: null, clarification_questions: ['Which metric do you mean?'] })
      : undefined)
    const user = userEvent.setup()
    render(<App />)
    await user.type(await screen.findByLabelText('Your question'), 'What about it?')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Investigate' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Investigate' }))
    expect(await screen.findByText('Which metric do you mean?')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Evidence' })).not.toBeInTheDocument()
    expect(screen.getByLabelText('Your question')).toHaveValue('What about it?')
  })

  it('opens a saved report from its address and deletes it after confirmation', async () => {
    window.history.replaceState({}, '', '/investigations/inv-1')
    const fetchMock = mockApi((url, init) => {
      if (url.endsWith('/investigations/inv-1')) return init?.method === 'DELETE' ? new Response(null, { status: 204 }) : jsonResponse(report)
      if (url.includes('/investigations?')) return jsonResponse({ items: [], total: 0 })
      return undefined
    })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    expect(await screen.findByText(/Nothing here yet/)).toBeInTheDocument()
  })

  it('offers sample data when there is no product, then uses it', async () => {
    window.history.replaceState({}, '', '/')
    let seeded = false
    mockApi((url, init) => {
      if (url.endsWith('/products')) return jsonResponse(seeded ? [PRODUCT] : [])
      if (url.endsWith('/demo/seed') && init?.method === 'POST') { seeded = true; return jsonResponse({ product_id: 'product-1' }, 201) }
      return undefined
    })
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Load the ShopEase sample' }))
    expect(await screen.findByLabelText('Your question')).toBeInTheDocument()
    expect(screen.getByLabelText('Product')).toHaveValue('product-1')
  })

  it('starts the demo without an account only when the server allows it', async () => {
    mockApi((url) => {
      if (url.endsWith('/config')) return jsonResponse({ demo_mode: true, interpreter: 'built-in rules' })
      if (url.endsWith('/demo/session')) return jsonResponse(authPayload, 201)
      return undefined
    }, false)
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: 'Try the demo' }))
    expect(await screen.findByText('What changed, and why?')).toBeInTheDocument()
  })

  it('searches feedback by meaning', async () => {
    window.history.replaceState({}, '', '/voice')
    const item = { id: 'f1', source: 'survey', text: 'Card was declined twice.', submitted_at: '2026-12-10T00:00:00Z', is_synthetic: true, sentiment: 'negative', feature_key: 'payments' }
    const fetchMock = mockApi((url) => {
      if (url.includes('/feedback/clusters/list')) return jsonResponse([])
      if (url.includes('/feedback/search?')) return jsonResponse([{ score: 1, matched_words: false, matched_meaning: true, feedback: item }])
      if (url.includes('/feedback?')) return jsonResponse({ items: [], total: 0 })
      return undefined
    })
    const user = userEvent.setup()
    render(<App />)
    await user.type(await screen.findByLabelText('Search feedback'), 'payment rejected{Enter}')
    expect(await screen.findByText('Card was declined twice.')).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('q=payment%20rejected'))).toBe(true)
  })
})
