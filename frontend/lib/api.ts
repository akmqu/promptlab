const API_BASE = (process.env.NEXT_PUBLIC_API_URL || '/api').replace(/\/+$/, '')

export interface User {
  id: number
  email: string
  display_name: string
  email_verified: boolean
  email_verified_at: string | null
  password_changed_at: string | null
  created_at: string
}

export interface AnalysisIssue {
  area: string
  detail: string
}

export interface AnalysisResult {
  summary: string
  issues: AnalysisIssue[]
  missing_context: string[]
  missing_constraints: string[]
  ambiguity: string[]
  expected_format: string | null
  hallucination_risks: string[]
  clarifying_questions: string[]
}

export interface Variant {
  name: string
  style: 'krotki' | 'rozbudowany' | 'krok_po_kroku'
  explanation: string
  content: string
}

export interface EvalScore {
  criterion: string
  original: number
  improved: number
  note?: string | null
}

export interface Example {
  id: string
  title: string
  category: string
  weak_prompt: string
  description: string
}

export interface SessionVariant {
  id: number
  name: string
  style: string
  explanation: string
  content: string
}

export interface SessionDetail {
  id: number
  title: string
  category: string | null
  original_prompt: string
  context: string | null
  analysis_json: string | null
  clarifying_json: string | null
  evaluation_json: string | null
  selected_variant_id: number | null
  created_at: string
  updated_at: string
  variants: SessionVariant[]
}

export interface SessionSummary {
  id: number
  title: string
  category: string | null
  original_prompt: string
  created_at: string
}

export interface ExperimentVersion {
  id: number
  label: string
  content: string
}

export interface Experiment {
  id: number
  title: string
  criteria: string[]
  evaluation_json: string | null
  created_at: string
  updated_at: string
  versions: ExperimentVersion[]
}

export interface ExperimentScoreRow {
  criterion: string
  scores: Record<string, number | null>
  feedback?: Record<string, string>
}

export interface VariantSummary {
  variant_label: string
  average_score: number | null
  exact_numerator: number | null
  exact_denominator: number | null
  available_count: number
  total_criteria_count: number
  completeness_ratio: number
  is_complete: boolean
  has_data: boolean
  evaluated_criteria: string[]
  missing_criteria: string[]
  is_best: boolean
  rank: number | null
  status_label: string
}

export interface EvaluationSummary {
  outcome: 'winner' | 'tie' | 'no_data' | 'insufficient_variants' | 'incomparable'
  scoring_direction: 'higher_is_better'
  scale_min: number
  scale_max: number
  aggregation_method: 'arithmetic_mean'
  weighted: boolean
  is_comparable: boolean
  is_complete: boolean
  total_criteria_count: number
  best_variants: string[]
  variants: VariantSummary[]
  message: string
  comparability_note: string | null
  warnings: string[]
}

export interface ExperimentEvaluateResult {
  rows: ExperimentScoreRow[]
  summary: EvaluationSummary
  disclaimer: string
}

export class ApiError extends Error {
  status: number
  isNetworkError: boolean

  constructor(status: number, message: string, isNetworkError = false) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.isNetworkError = isNetworkError
  }
}

function defaultErrorForStatus(status: number): string {
  if (status === 401) {
    return 'Sesja wygasła lub wymagane jest zalogowanie.'
  }
  if (status === 403) {
    return 'Brak uprawnień do wykonania tej operacji. Odśwież stronę i spróbuj ponownie.'
  }
  if (status === 404) {
    return 'Nie znaleziono żądanego zasobu.'
  }
  if (status === 429) {
    return 'Zbyt wiele prób. Odczekaj chwilę i spróbuj ponownie.'
  }
  if (status >= 500) {
    return 'Wystąpił błąd po stronie serwera. Spróbuj ponownie później.'
  }
  return 'Wystąpił błąd podczas przetwarzania żądania.'
}

function extractErrorMessage(data: unknown, status: number): string {
  if (data && typeof data === 'object' && 'detail' in data) {
    const detail = (data as { detail?: unknown }).detail
    if (typeof detail === 'string' && detail.trim()) {
      return detail.trim()
    }
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => {
          if (item && typeof item === 'object' && 'msg' in item && typeof item.msg === 'string') {
            return item.msg.replace(/^Value error,\s*/i, '').trim()
          }
          return ''
        })
        .filter(Boolean)
      if (messages.length > 0) {
        return messages.join(' ')
      }
    }
  }
  return defaultErrorForStatus(status)
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: unknown
  query?: Record<string, string | undefined>
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, query } = options
  let url = `${API_BASE}${path}`

  if (query) {
    const params = new URLSearchParams()
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== '') {
        params.set(key, value)
      }
    }
    const qs = params.toString()
    if (qs) {
      url += `?${qs}`
    }
  }

  const headers: Record<string, string> = {
    'X-Requested-With': 'XMLHttpRequest',
  }
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
  }

  let response: Response
  try {
    response = await fetch(url, {
      method,
      credentials: 'include',
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    })
  } catch {
    throw new ApiError(
      0,
      'Nie udało się połączyć z serwerem. Sprawdź połączenie z internetem i spróbuj ponownie.',
      true,
    )
  }

  const text = await response.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = null
    }
  }

  if (!response.ok) {
    throw new ApiError(response.status, extractErrorMessage(data, response.status), false)
  }

  return data as T
}

export const api = {
  register(payload: { email: string; password: [REDACTED]; display_name: string }): Promise<User> {
    return request<User>('/auth/register', { method: 'POST', body: payload })
  },

  login(payload: { email: string; password: [REDACTED] }): Promise<User> {
    return request<User>('/auth/login', { method: 'POST', body: payload })
  },

  logout(): Promise<{ message: string }> {
    return request<{ message: string }>('/auth/logout', { method: 'POST' })
  },

  me(): Promise<User> {
    return request<User>('/auth/me')
  },

  session(): Promise<{ authenticated: boolean; user: User | null }> {
    return request<{ authenticated: boolean; user: User | null }>('/auth/session')
  },

  changePassword(payload: {
    current_password: [REDACTED]
    new_password: [REDACTED]
    confirm_password: [REDACTED]
  }): Promise<{ message: string; user: User }> {
    return request<{ message: string; user: User }>('/auth/change-password', {
      method: 'POST',
      body: payload,
    })
  },

  forgotPassword(payload: { email: string }): Promise<{ message: string }> {
    return request<{ message: string }>('/auth/forgot-password', {
      method: 'POST',
      body: payload,
    })
  },

  resetPassword(payload: {
    token: string
    new_password: [REDACTED]
    confirm_password: [REDACTED]
  }): Promise<{ message: string }> {
    return request<{ message: string }>('/auth/reset-password', {
      method: 'POST',
      body: payload,
    })
  },

  deleteAccount(payload: { current_password: [REDACTED] }): Promise<{ message: string }> {
    return request<{ message: string }>('/auth/account', {
      method: 'DELETE',
      body: payload,
    })
  },

  verifyEmail(payload: { token: string }): Promise<{
    message: string
    email_verified: boolean
    email_verified_at: string | null
  }> {
    return request<{
      message: string
      email_verified: boolean
      email_verified_at: string | null
    }>('/auth/verify-email', {
      method: 'POST',
      body: payload,
    })
  },

  resendVerification(payload?: { email?: string | null }): Promise<{
    message: string
    sent: boolean
    already_verified: boolean
    cooldown_seconds: number
  }> {
    return request<{
      message: string
      sent: boolean
      already_verified: boolean
      cooldown_seconds: number
    }>('/auth/resend-verification', {
      method: 'POST',
      body: payload ?? {},
    })
  },

  analyze(payload: {
    prompt: string
    category?: string
    context?: string
  }): Promise<AnalysisResult> {
    return request<AnalysisResult>('/prompts/analyze', {
      method: 'POST',
      body: payload,
    })
  },

  generate(payload: {
    prompt: string
    category?: string
    context?: string
    answers?: { question: string; answer: string }[]
    save?: boolean
  }): Promise<{ variants: Variant[]; session_id: number | null }> {
    return request<{ variants: Variant[]; session_id: number | null }>('/prompts/generate', {
      method: 'POST',
      body: payload,
    })
  },

  refine(payload: {
    prompt: string
    action: 'skroc' | 'formalny' | 'ograniczenia' | 'halucynacje'
  }): Promise<{ content: string; action: string }> {
    return request<{ content: string; action: string }>('/prompts/refine', {
      method: 'POST',
      body: payload,
    })
  },

  evaluate(payload: {
    original_prompt: string
    improved_prompt: string
  }): Promise<{ scores: EvalScore[]; disclaimer: string }> {
    return request<{ scores: EvalScore[]; disclaimer: string }>('/prompts/evaluate', {
      method: 'POST',
      body: payload,
    })
  },

  examples(params?: { q?: string; category?: string }): Promise<Example[]> {
    return request<Example[]>('/examples', {
      query: params,
    })
  },

  listHistory(): Promise<SessionSummary[]> {
    return request<SessionSummary[]>('/history')
  },

  createHistory(payload: {
    title?: string
    category?: string
    original_prompt: string
    context?: string
    analysis_json?: string
    clarifying_json?: string
    evaluation_json?: string
    variants: Variant[]
    selected_variant_index?: number
  }): Promise<SessionDetail> {
    return request<SessionDetail>('/history', {
      method: 'POST',
      body: payload,
    })
  },

  getHistory(id: number): Promise<SessionDetail> {
    return request<SessionDetail>(`/history/${id}`)
  },

  updateHistory(
    id: number,
    payload: {
      title?: string
      selected_variant_id?: number
      evaluation_json?: string
      clarifying_json?: string
    },
  ): Promise<SessionDetail> {
    return request<SessionDetail>(`/history/${id}`, {
      method: 'PATCH',
      body: payload,
    })
  },

  deleteHistory(id: number): Promise<{ message: string }> {
    return request<{ message: string }>(`/history/${id}`, {
      method: 'DELETE',
    })
  },

  listExperiments(): Promise<Experiment[]> {
    return request<Experiment[]>('/experiments')
  },

  createExperiment(payload: {
    title: string
    criteria: string[]
    versions: { label: 'V1' | 'V2' | 'V3'; content: string }[]
  }): Promise<Experiment> {
    return request<Experiment>('/experiments', {
      method: 'POST',
      body: payload,
    })
  },

  getExperiment(id: number): Promise<Experiment> {
    return request<Experiment>(`/experiments/${id}`)
  },

  updateExperiment(
    id: number,
    payload: {
      title?: string
      criteria?: string[]
      versions?: { label: 'V1' | 'V2' | 'V3'; content: string }[]
    },
  ): Promise<Experiment> {
    return request<Experiment>(`/experiments/${id}`, {
      method: 'PUT',
      body: payload,
    })
  },

  deleteExperiment(id: number): Promise<{ message: string }> {
    return request<{ message: string }>(`/experiments/${id}`, {
      method: 'DELETE',
    })
  },

  evaluateExperiment(
    id: number,
    payload?: { criteria?: string[] },
  ): Promise<ExperimentEvaluateResult> {
    return request<ExperimentEvaluateResult>(`/experiments/${id}/evaluate`, {
      method: 'POST',
      body: payload ?? {},
    })
  },
}