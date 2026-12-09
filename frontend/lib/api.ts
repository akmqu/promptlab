/**
 * Default: same-origin requests (empty base) so the session cookie is set on the
 * Next.js host and proxied to FastAPI via next.config rewrites.
 * Set NEXT_PUBLIC_API_URL only if you intentionally call the API directly
 * (then frontend and API must share the same hostname, e.g. both localhost).
 */
const API_BASE = (process.env.NEXT_PUBLIC_API_URL || '').replace(/\/$/, '')

export class ApiError extends Error {
  status: number
  isNetworkError: boolean

  constructor(status: number, message: string, isNetworkError = false) {
    super(message)
    this.status = status
    this.isNetworkError = isNetworkError
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...options,
      cache: 'no-store',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json',
        'X-Requested-With': 'XMLHttpRequest',
        ...(options.headers || {}),
      },
    })
  } catch {
    throw new ApiError(
      0,
      'Brak połączenia z serwerem. Sprawdź połączenie sieciowe i spróbuj ponownie.',
      true,
    )
  }

  if (!res.ok) {
    let detail = 'Wystąpił błąd żądania'
    try {
      const data = await res.json()
      if (typeof data?.detail === 'string') {
        detail = data.detail
      } else if (Array.isArray(data?.detail)) {
        detail =
          data.detail
            .map((d: { msg?: string }) => (d.msg || '').replace(/^Value error,\s*/i, ''))
            .filter(Boolean)
            .join(' ') || detail
      }
    } catch {
      /* ignore non-JSON error body */
    }
    throw new ApiError(res.status, detail, false)
  }

  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

export type User = {
  id: number
  email: string
  display_name: string
  email_verified: boolean
  email_verified_at: string | null
  password_changed_at: string | null
  created_at: string
}

export type PasswordChangeResult = {
  message: string
  user: User
}

export type EmailVerifyResult = {
  message: string
  email_verified: boolean
  email_verified_at: string | null
}

export type ResendVerificationResult = {
  message: string
  sent: boolean
  already_verified: boolean
  cooldown_seconds: number
}

export type AnalysisResult = {
  summary: string
  issues: { area: string; detail: string }[]
  missing_context: string[]
  missing_constraints: string[]
  ambiguity: string[]
  expected_format: string | null
  hallucination_risks: string[]
  clarifying_questions: string[]
}

export type Variant = {
  name: string
  style: 'krotki' | 'rozbudowany' | 'krok_po_kroku'
  explanation: string
  content: string
}

export type Example = {
  id: string
  title: string
  category: string
  weak_prompt: string
  description: string
}

export type SessionSummary = {
  id: number
  title: string
  category: string | null
  original_prompt: string
  created_at: string
}

export type SessionDetail = SessionSummary & {
  context: string | null
  analysis_json: string | null
  clarifying_json: string | null
  evaluation_json: string | null
  selected_variant_id: number | null
  updated_at: string
  variants: {
    id: number
    name: string
    style: string
    explanation: string
    content: string
  }[]
}

export type CompletenessStatus = 'complete' | 'partial' | 'empty'

export type ComparisonStatus =
  | 'winner'
  | 'tie'
  | 'incomparable'
  | 'single_variant_only'
  | 'no_data'

export type VariantEvaluationSummary = {
  variant_id: string
  valid_count: number
  total_criteria: number
  missing_count: number
  invalid_count: number
  mean_score: number | null
  display_score: string | null
  completeness: CompletenessStatus
  is_best: boolean
  rank: number | null
  evaluated_criteria: string[]
  status_note: string | null
}

export type EvaluationSummary = {
  scale_min: number
  scale_max: number
  higher_is_better: boolean
  uses_weights: boolean
  total_criteria: number
  evaluated_criteria_count: number
  comparison_status: ComparisonStatus
  is_comparable: boolean
  has_incomplete_data: boolean
  has_invalid_data: boolean
  best_variants: string[]
  best_score: number | null
  best_display_score: string | null
  message: string
  variants: VariantEvaluationSummary[]
  warnings: string[]
}

export type ExperimentScoreRow = {
  criterion: string
  scores: Record<string, number | null>
  feedback: Record<string, string>
}

export type ExperimentEvaluationResult = {
  rows: ExperimentScoreRow[]
  summary: EvaluationSummary
  disclaimer: string
}

export type Experiment = {
  id: number
  title: string
  criteria: string[]
  evaluation_json: string | null
  evaluation?: ExperimentEvaluationResult | null
  created_at: string
  updated_at: string
  versions: { id: number; label: string; content: string }[]
}

export type EvalScore = {
  criterion: string
  original: number
  improved: number
  note?: string | null
}

export const api = {
  health: () =>
    request<{ status: string; gemini_configured: boolean; smtp_configured?: boolean }>('/health'),
  session: () => request<{ authenticated: boolean; user: User | null }>('/api/auth/session'),
  me: () => request<User>('/api/auth/me'),
  register: (body: { email: string; password: string; display_name: string }) =>
    request<User>('/api/auth/register', { method: 'POST', body: JSON.stringify(body) }),
  login: (body: { email: string; password: string }) =>
    request<User>('/api/auth/login', { method: 'POST', body: JSON.stringify(body) }),
  logout: () => request<{ message: string }>('/api/auth/logout', { method: 'POST' }),
  changePassword: (body: {
    current_password: string
    new_password: string
    confirm_password: string
  }) =>
    request<PasswordChangeResult>('/api/auth/change-password', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  deleteAccount: (body: { current_password: string }) =>
    request<{ message: string }>('/api/auth/account', {
      method: 'DELETE',
      body: JSON.stringify(body),
    }),
  verifyEmail: (body: { token: string }) =>
    request<EmailVerifyResult>('/api/auth/verify-email', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  resendVerification: (body?: { email?: string }) =>
    request<ResendVerificationResult>('/api/auth/resend-verification', {
      method: 'POST',
      body: JSON.stringify(body || {}),
    }),
  analyze: (body: { prompt: string; category?: string; context?: string }) =>
    request<AnalysisResult>('/api/prompts/analyze', { method: 'POST', body: JSON.stringify(body) }),
  generate: (body: {
    prompt: string
    category?: string
    context?: string
    answers?: { question: string; answer: string }[]
    save?: boolean
  }) =>
    request<{ variants: Variant[]; session_id: number | null }>('/api/prompts/generate', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  refine: (body: { prompt: string; action: 'skroc' | 'formalny' | 'ograniczenia' | 'halucynacje' }) =>
    request<{ content: string; action: string }>('/api/prompts/refine', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  evaluate: (body: { original_prompt: string; improved_prompt: string }) =>
    request<{ scores: EvalScore[]; disclaimer: string }>('/api/prompts/evaluate', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  examples: (params?: { q?: string; category?: string }) => {
    const qs = new URLSearchParams()
    if (params?.q) qs.set('q', params.q)
    if (params?.category) qs.set('category', params.category)
    const suffix = qs.toString() ? `?${qs}` : ''
    return request<Example[]>(`/api/examples${suffix}`)
  },
  listHistory: () => request<SessionSummary[]>('/api/history'),
  getHistory: (id: number) => request<SessionDetail>(`/api/history/${id}`),
  createHistory: (body: Record<string, unknown>) =>
    request<SessionDetail>('/api/history', { method: 'POST', body: JSON.stringify(body) }),
  deleteHistory: (id: number) =>
    request<{ message: string }>(`/api/history/${id}`, { method: 'DELETE' }),
  listExperiments: () => request<Experiment[]>('/api/experiments'),
  createExperiment: (body: {
    title: string
    criteria: string[]
    versions: { label: 'V1' | 'V2' | 'V3'; content: string }[]
  }) => request<Experiment>('/api/experiments', { method: 'POST', body: JSON.stringify(body) }),
  updateExperiment: (id: number, body: Record<string, unknown>) =>
    request<Experiment>(`/api/experiments/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteExperiment: (id: number) =>
    request<{ message: string }>(`/api/experiments/${id}`, { method: 'DELETE' }),
  evaluateExperiment: (id: number) =>
    request<ExperimentEvaluationResult>(`/api/experiments/${id}/evaluate`, {
      method: 'POST',
      body: '{}',
    }),
}