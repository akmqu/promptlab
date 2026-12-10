'use client'

import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import {
  AlertCircle, AlertTriangle, ArrowRight, Award, BarChart3, BookOpen, Check, CheckCircle2,
  ChevronDown, ChevronRight, Copy, Eye, EyeOff, History, Info, KeyRound, Lightbulb, LogOut,
  Mail, Menu, Plus, RefreshCw, Scale, Search, Settings, ShieldAlert, ShieldCheck, Sparkles,
  TestTube2, Trash2, Trophy, Wand2, X, Zap,
} from 'lucide-react'
import {
  AnalysisResult, ApiError, EvalScore, EvaluationSummary, Example, Experiment,
  ExperimentEvaluateResult, ExperimentScoreRow, SessionDetail, SessionSummary, User, Variant,
  VariantSummary, api,
} from '@/lib/api'

const navItems = [
  { id: 'dashboard', label: 'Dashboard', icon: BarChart3 },
  { id: 'examples', label: 'Przykłady', icon: BookOpen },
  { id: 'history', label: 'Historia', icon: History },
  { id: 'tests', label: 'Testy promptów', icon: TestTube2 },
  { id: 'settings', label: 'Ustawienia', icon: Settings },
] as const

const CATEGORIES = ['Marketing', 'Pisanie', 'Programowanie', 'Edukacja', 'Produktywność', 'Tłumaczenie', 'Prezentacje', 'Planowanie', 'Inne']
const GEMINI_UNAVAILABLE_MESSAGE = 'Gemini jest chwilowo niedostępne. Spróbuj ponownie później.'
const CANONICAL_VERSION_LABELS = ['V1', 'V2', 'V3'] as const

type AppView = 'landing' | 'app' | 'auth' | 'forgot-password'
type AppPage = (typeof navItems)[number]['id']
type AuthMode = 'login' | 'register' | 'forgot'
type ToastType = 'success' | 'error' | 'warning' | 'info'
type ToastMessage = { id: number; type: ToastType; message: string }
type OpStatus = 'idle' | 'submitting' | 'success' | 'validation_error' | 'auth_error' | 'server_error' | 'network_error'
type ExperimentSeed = { title: string; v1: string; v2: string; v3: string; activeSlot: 'V1' | 'V2' | 'V3' }
type ExactScaledScore = { scaledSum: number; count: number }
type SavedDashboardEvaluation = {
  scores?: EvalScore[]
  disclaimer?: string
  improved_prompt?: string
  refined_style?: Variant['style']
}

const VALID_PAGES: AppPage[] = ['dashboard', 'examples', 'history', 'tests', 'settings']

function parseLocationState(): { view: AppView | null; page: AppPage; authMode: 'login' | 'register' } {
  if (typeof window === 'undefined') {
    return { view: null, page: 'dashboard', authMode: 'login' }
  }
  const params = new URLSearchParams(window.location.search)
  const rawView = params.get('view')
  const rawPage = params.get('page')
  const rawMode = params.get('mode')

  const page: AppPage = VALID_PAGES.includes(rawPage as AppPage) ? (rawPage as AppPage) : 'dashboard'
  const authMode: 'login' | 'register' = rawMode === 'register' ? 'register' : 'login'

  if (rawView === 'landing' || rawView === 'app' || rawView === 'auth' || rawView === 'forgot-password') {
    return { view: rawView, page, authMode }
  }
  if (rawPage && VALID_PAGES.includes(rawPage as AppPage)) {
    return { view: 'app', page, authMode }
  }
  return { view: null, page, authMode }
}

function buildUrlForState(view: AppView, page: AppPage, authMode: 'login' | 'register' = 'login'): string {
  if (view === 'landing') {
    return '/'
  }
  const params = new URLSearchParams()
  if (view === 'forgot-password') {
    params.set('view', 'forgot-password')
    return `/?${params.toString()}`
  }
  if (view === 'auth') {
    params.set('view', 'auth')
    if (authMode === 'register') {
      params.set('mode', 'register')
    }
    return `/?${params.toString()}`
  }
  params.set('view', 'app')
  params.set('page', page)
  return `/?${params.toString()}`
}

function Logo({ onHome, compact = false }: { onHome?: () => void; compact?: boolean }) {
  const content = (
    <>
      <span className="brand-mark"><Sparkles size={15} /></span>
      <span>Prompt<span className="brand-accent">Lab</span></span>
    </>
  )
  const compactStyle = compact ? { paddingLeft: 0, paddingRight: 0 } : undefined
  return onHome
    ? (
      <button
        type="button"
        className="brand brand-home-button"
        style={compactStyle}
        onClick={onHome}
        aria-label="Przejdź na stronę startową PromptLab"
      >
        {content}
      </button>
    )
    : <div className="brand" style={compactStyle}>{content}</div>
}

function errMsg(e: unknown) {
  if (e instanceof ApiError) return e.message
  if (e instanceof Error) return e.message
  return 'Nieoczekiwany błąd'
}

function parseSavedJson<T>(value: string | null): T | null {
  if (!value) return null
  try {
    return JSON.parse(value) as T
  } catch {
    return null
  }
}

function isValidScore(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 1 && value <= 10
}

function computeValidPairAverages(scores: EvalScore[] | null) {
  if (!scores || scores.length === 0) {
    return { originalAvg: null as number | null, improvedAvg: null as number | null, originalCount: 0, improvedCount: 0 }
  }
  const validOriginal = scores.map((s) => s.original).filter(isValidScore)
  const validImproved = scores.map((s) => s.improved).filter(isValidScore)
  return {
    originalAvg: validOriginal.length > 0 ? validOriginal.reduce((a, b) => a + b, 0) / validOriginal.length : null,
    improvedAvg: validImproved.length > 0 ? validImproved.reduce((a, b) => a + b, 0) / validImproved.length : null,
    originalCount: validOriginal.length,
    improvedCount: validImproved.length,
  }
}

function buildFallbackExperimentEvaluation(
  rawRows: unknown[],
  expectedCriteria: string[],
  variantLabels: string[],
  disclaimer?: string,
): ExperimentEvaluateResult {
  const labels = CANONICAL_VERSION_LABELS.filter((lbl) => variantLabels.includes(lbl))
  const effectiveLabels: string[] = labels.length > 0 ? [...labels] : [...CANONICAL_VERSION_LABELS]
  const warnings: string[] = []
  const rowMap = new Map<string, ExperimentScoreRow>()

  rawRows.forEach((rawRow) => {
    if (!rawRow || typeof rawRow !== 'object') return
    const record = rawRow as Record<string, unknown>
    const crit = typeof record.criterion === 'string' ? record.criterion.trim() : ''
    if (!crit || rowMap.has(crit.toLowerCase())) return
    const rawScores = (record.scores && typeof record.scores === 'object' ? record.scores : {}) as Record<string, unknown>
    const rawFeedback = (record.feedback && typeof record.feedback === 'object' ? record.feedback : {}) as Record<string, unknown>

    const sanitizedScores: Record<string, number | null> = {}
    const sanitizedFeedback: Record<string, string> = {}

    for (const lbl of effectiveLabels) {
      const val = rawScores[lbl]
      if (val === undefined || val === null || (typeof val === 'string' && val.trim() === '')) {
        sanitizedScores[lbl] = null
      } else if (isValidScore(val)) {
        sanitizedScores[lbl] = val
      } else {
        sanitizedScores[lbl] = null
        warnings.push(`Wykluczono nieprawidłową ocenę dla ${lbl} w kryterium '${crit}'.`)
      }
      const fb = rawFeedback[lbl]
      if (typeof fb === 'string' && fb.trim()) {
        sanitizedFeedback[lbl] = fb.trim()
      }
    }

    rowMap.set(crit.toLowerCase(), {
      criterion: crit,
      scores: sanitizedScores,
      feedback: sanitizedFeedback,
    })
  })

  const criteriaList = expectedCriteria.length > 0
    ? expectedCriteria
    : Array.from(rowMap.values()).map((r) => r.criterion)

  const rows: ExperimentScoreRow[] = criteriaList.map((crit) => {
    const existing = rowMap.get(crit.toLowerCase())
    if (existing) return { ...existing, criterion: crit }
    const emptyScores: Record<string, number | null> = {}
    for (const lbl of effectiveLabels) emptyScores[lbl] = null
    return { criterion: crit, scores: emptyScores, feedback: {} }
  })

  const totalCriteria = rows.length
  const scaledScoresByLabel = new Map<string, ExactScaledScore>()

  const variants: VariantSummary[] = effectiveLabels.map((lbl) => {
    const evaluatedCriteria: string[] = []
    const missingCriteria: string[] = []
    const validScores: number[] = []

    for (const row of rows) {
      const val = row.scores[lbl]
      if (isValidScore(val)) {
        evaluatedCriteria.push(row.criterion)
        validScores.push(val)
      } else {
        missingCriteria.push(row.criterion)
      }
    }

    const availableCount = validScores.length
    const hasData = availableCount > 0
    const isComplete = totalCriteria > 0 && availableCount === totalCriteria
    const completenessRatio = totalCriteria > 0 ? Number((availableCount / totalCriteria).toFixed(4)) : 0

    let averageScore: number | null = null
    if (hasData) {
      const scaledSum = validScores.reduce((acc, s) => acc + Math.round(s * 1_000_000), 0)
      scaledScoresByLabel.set(lbl, { scaledSum, count: availableCount })
      const rawAvg = validScores.reduce((acc, n) => acc + n, 0) / availableCount
      averageScore = Number(rawAvg.toFixed(2))
    }

    return {
      variant_label: lbl,
      average_score: averageScore,
      exact_numerator: null,
      exact_denominator: null,
      available_count: availableCount,
      total_criteria_count: totalCriteria,
      completeness_ratio: completenessRatio,
      is_complete: isComplete,
      has_data: hasData,
      evaluated_criteria: evaluatedCriteria,
      missing_criteria: missingCriteria,
      is_best: false,
      rank: null,
      status_label: hasData ? 'Oceniony' : 'Brak ocen',
    }
  })

  const evaluated = variants.filter((v) => v.has_data)
  const resolvedDisclaimer = disclaimer || 'Oceny są szacunkami modelu AI i mogą się różnić między uruchomieniami. Nie stanowią dowodu statystycznej przewagi.'

  if (evaluated.length === 0) {
    return {
      rows,
      disclaimer: resolvedDisclaimer,
      summary: {
        outcome: 'no_data',
        scoring_direction: 'higher_is_better',
        scale_min: 1,
        scale_max: 10,
        aggregation_method: 'arithmetic_mean',
        weighted: false,
        is_comparable: false,
        is_complete: false,
        total_criteria_count: totalCriteria,
        best_variants: [],
        variants,
        message: 'Brak wystarczających danych do obliczenia średniej i wskazania najlepszego wariantu.',
        comparability_note: null,
        warnings,
      },
    }
  }

  if (evaluated.length === 1) {
    const sole = evaluated[0]
    sole.status_label = sole.is_complete
      ? 'Jedyny oceniony wariant'
      : `Jedyny oceniony wariant (${sole.available_count}/${sole.total_criteria_count})`
    return {
      rows,
      disclaimer: resolvedDisclaimer,
      summary: {
        outcome: 'insufficient_variants',
        scoring_direction: 'higher_is_better',
        scale_min: 1,
        scale_max: 10,
        aggregation_method: 'arithmetic_mean',
        weighted: false,
        is_comparable: false,
        is_complete: false,
        total_criteria_count: totalCriteria,
        best_variants: [],
        variants,
        message: `Oceniono tylko jeden wariant (${sole.variant_label}: średnia ${(sole.average_score ?? 0).toFixed(2)} / 10 z ${sole.available_count}/${sole.total_criteria_count} kryteriów) — brak innych ocenionych wariantów do porównania.`,
        comparability_note: 'Do wskazania najlepszego wariantu potrzebne są co najmniej dwa wariantów z dostępnymi ocenami.',
        warnings,
      },
    }
  }

  const signatureSet = new Set(evaluated.map((v) => JSON.stringify(v.evaluated_criteria)))
  if (signatureSet.size > 1) {
    for (const v of evaluated) {
      v.status_label = v.is_complete
        ? `Wynik kompletny (${v.available_count}/${v.total_criteria_count})`
        : `Wynik częściowy (${v.available_count}/${v.total_criteria_count})`
    }
    return {
      rows,
      disclaimer: resolvedDisclaimer,
      summary: {
        outcome: 'incomparable',
        scoring_direction: 'higher_is_better',
        scale_min: 1,
        scale_max: 10,
        aggregation_method: 'arithmetic_mean',
        weighted: false,
        is_comparable: false,
        is_complete: false,
        total_criteria_count: totalCriteria,
        best_variants: [],
        variants,
        message: 'Wyniki ewaluacji nie są w pełni porównywalne między wariantami — nie wskazano rozstrzygającego zwycięzcy.',
        comparability_note: 'Warianty posiadają oceny dla różnej liczby lub różnych zestawów kryteriów. Wyższa średnia oparta na niepełnym zestawie kryteriów nie stanowi rzetelnego rozstrzygnięcia.',
        warnings,
      },
    }
  }

  const sorted = [...evaluated].sort((a, b) => {
    const sa = scaledScoresByLabel.get(a.variant_label)!
    const sb = scaledScoresByLabel.get(b.variant_label)!
    const diff = sb.scaledSum * sa.count - sa.scaledSum * sb.count
    if (diff !== 0) return diff > 0 ? 1 : -1
    return effectiveLabels.indexOf(a.variant_label) - effectiveLabels.indexOf(b.variant_label)
  })

  const topScaled = scaledScoresByLabel.get(sorted[0].variant_label)!
  const winners = variants.filter((v) => {
    if (!v.has_data) return false
    const sv = scaledScoresByLabel.get(v.variant_label)!
    return sv.scaledSum * topScaled.count === topScaled.scaledSum * sv.count
  })

  const allComplete = variants.length > 0 && totalCriteria > 0 && variants.every((v) => v.is_complete)
  const partialEvaluated = !evaluated.every((v) => v.is_complete)
  const bestLabels = winners.map((w) => w.variant_label)

  if (winners.length >= 2) {
    for (const w of winners) {
      w.is_best = true
      w.rank = 1
      w.status_label = 'Najlepszy wariant (remis)'
    }
    const phrase = bestLabels.length === 2 ? `${bestLabels[0]} i ${bestLabels[1]}` : bestLabels.join(', ')
    return {
      rows,
      disclaimer: resolvedDisclaimer,
      summary: {
        outcome: 'tie',
        scoring_direction: 'higher_is_better',
        scale_min: 1,
        scale_max: 10,
        aggregation_method: 'arithmetic_mean',
        weighted: false,
        is_comparable: true,
        is_complete: allComplete,
        total_criteria_count: totalCriteria,
        best_variants: bestLabels,
        variants,
        message: `Remis ex aequo: warianty ${phrase} uzyskały identyczną najwyższą średnią ocenę ${(winners[0].average_score ?? 0).toFixed(2)} / 10 (${winners[0].available_count}/${winners[0].total_criteria_count} kryteriów).`,
        comparability_note: partialEvaluated
          ? `Ewaluacja jest częściowa: wszystkie porównane warianty oceniono na tym samym podzbiorze ${evaluated[0].available_count}/${evaluated[0].total_criteria_count} kryteriów.`
          : null,
        warnings,
      },
    }
  }

  const winner = winners[0]
  winner.is_best = true
  winner.rank = 1
  winner.status_label = partialEvaluated
    ? `Najlepszy wariant (częściowe: ${winner.available_count}/${winner.total_criteria_count})`
    : 'Najlepszy wariant'

  return {
    rows,
    disclaimer: resolvedDisclaimer,
    summary: {
      outcome: 'winner',
      scoring_direction: 'higher_is_better',
      scale_min: 1,
      scale_max: 10,
      aggregation_method: 'arithmetic_mean',
      weighted: false,
      is_comparable: true,
      is_complete: allComplete,
      total_criteria_count: totalCriteria,
      best_variants: bestLabels,
      variants,
      message: `Najlepszy wariant: ${winner.variant_label} ze średnią oceną ${(winner.average_score ?? 0).toFixed(2)} / 10 (${winner.available_count}/${winner.total_criteria_count} kryteriów).`,
      comparability_note: partialEvaluated
        ? `Ewaluacja jest częściowa: wszystkie porównane warianty oceniono na tym samym podzbiorze ${evaluated[0].available_count}/${evaluated[0].total_criteria_count} kryteriów.`
        : null,
      warnings,
    },
  }
}

function resolveStoredExperimentEvaluation(
  evaluationJson: string | null,
  expectedCriteria: string[],
  variantLabels: string[],
): ExperimentEvaluateResult | null {
  if (!evaluationJson) return null
  const parsed = parseSavedJson<Record<string, unknown>>(evaluationJson)
  if (!parsed || !Array.isArray(parsed.rows)) return null

  if (parsed.summary && typeof parsed.summary === 'object') {
    return {
      rows: parsed.rows as ExperimentScoreRow[],
      summary: parsed.summary as EvaluationSummary,
      disclaimer:
        typeof parsed.disclaimer === 'string'
          ? parsed.disclaimer
          : 'Oceny są szacunkami modelu AI i mogą się różnić między uruchomieniami. Nie stanowią dowodu statystycznej przewagi.',
    }
  }

  return buildFallbackExperimentEvaluation(
    parsed.rows,
    expectedCriteria,
    variantLabels,
    typeof parsed.disclaimer === 'string' ? parsed.disclaimer : undefined,
  )
}

function isVariantStyle(style: string): style is Variant['style'] {
  return style === 'krotki' || style === 'rozbudowany' || style === 'krok_po_kroku'
}

function hasVariantStyle(
  variant: SessionDetail['variants'][number],
): variant is SessionDetail['variants'][number] & { style: Variant['style'] } {
  return isVariantStyle(variant.style)
}

function ToastItem({ toast, onDismiss }: { toast: ToastMessage; onDismiss: (id: number) => void }) {
  const [isClosing, setIsClosing] = useState(false)

  useEffect(() => {
    const timer = window.setTimeout(() => setIsClosing(true), 5000)
    return () => window.clearTimeout(timer)
  }, [])

  useEffect(() => {
    if (!isClosing) return
    const timer = window.setTimeout(() => onDismiss(toast.id), 180)
    return () => window.clearTimeout(timer)
  }, [isClosing, onDismiss, toast.id])

  const Icon =
    toast.type === 'success'
      ? CheckCircle2
      : toast.type === 'warning'
        ? AlertTriangle
        : toast.type === 'info'
          ? Info
          : AlertCircle

  return (
    <div
      className={`toast-item is-${toast.type}${isClosing ? ' is-closing' : ''}`}
      role={toast.type === 'error' ? 'alert' : 'status'}
    >
      <Icon size={17} aria-hidden="true" />
      <div className="toast-body">{toast.message}</div>
      <button
        type="button"
        className="toast-close"
        onClick={() => setIsClosing(true)}
        aria-label="Zamknij powiadomienie"
      >
        <X size={16} />
      </button>
    </div>
  )
}

function ToastContainer({ toasts, onDismiss }: { toasts: ToastMessage[]; onDismiss: (id: number) => void }) {
  if (toasts.length === 0) return null
  return (
    <div className="toast-container" aria-live="polite" aria-label="Powiadomienia">
      {toasts.map((toast) => (
        <ToastItem key={toast.id} toast={toast} onDismiss={onDismiss} />
      ))}
    </div>
  )
}

function classifyApiError(e: unknown): { status: OpStatus; message: string } {
  if (e instanceof ApiError) {
    if (e.isNetworkError || e.status === 0) {
      return { status: 'network_error', message: e.message }
    }
    if (e.status === 401 || e.status === 403) {
      return { status: 'auth_error', message: e.message }
    }
    if (e.status === 400 || e.status === 422 || e.status === 429) {
      return { status: 'validation_error', message: e.message }
    }
    return { status: 'server_error', message: e.message }
  }
  return { status: 'server_error', message: errMsg(e) }
}

function evaluatePasswordRules(password: string, confirmPassword: string, currentPassword: string, email?: string) {
  const byteLength = new TextEncoder().encode(password).length
  return {
    minLength: password.length >= 8,
    maxBytes: byteLength <= 72,
    hasLower: /[a-z\p{Ll}]/u.test(password),
    hasUpper: /[A-Z\p{Lu}]/u.test(password),
    hasDigitOrSymbol: /[0-9]|[^A-Za-z0-9\p{L}]/u.test(password),
    notSameAsCurrent: !currentPassword || password !== currentPassword,
    notSameAsEmail: !email || password.trim().toLowerCase() !== email.trim().toLowerCase(),
    matchesConfirm: password.length > 0 && password === confirmPassword,
  }
}

function Sidebar({
  page, setPage, onNew, open, onClose, user, onLogout, onLogin, onHome,
}: {
  page: AppPage
  setPage: (p: AppPage) => void
  onNew: () => void
  open: boolean
  onClose: () => void
  user: User | null
  onLogout: () => void
  onLogin: () => void
  onHome: () => void
}) {
  return (
    <aside id="workspace-sidebar" className={`sidebar ${open ? 'open' : ''}`}>
      <div className="sidebar-main">
        <div>
          <Logo onHome={onHome} />
          <button type="button" className="new-button" onClick={() => { onNew(); onClose() }}>
            <Plus size={16} /> Nowy prompt
          </button>
        </div>
        <nav className="side-nav" aria-label="Główna nawigacja">
          <span className="nav-label">WORKSPACE</span>
          {navItems.map(({ id, label, icon: Icon }) => (
            <button
              type="button"
              key={id}
              onClick={() => { setPage(id); onClose() }}
              className={`nav-item ${page === id ? 'active' : ''}`}
              aria-current={page === id ? 'page' : undefined}
            >
              <Icon size={17} />{label}
            </button>
          ))}
        </nav>
      </div>
      <div className="sidebar-bottom">
        <div className="demo-note">
          <Info size={14} />
          <span>
            {user
              ? user.email_verified
                ? 'Konto aktywne · E-mail potwierdzony'
                : 'Konto aktywne · E-mail niepotwierdzony'
              : 'Tryb gościa — historia lokalna nie jest zapisywana'}
          </span>
        </div>
        <div className="profile">
          <div className="avatar">{(user?.display_name || 'Gość').slice(0, 2).toUpperCase()}</div>
          <div>
            <strong>{user?.display_name || 'Gość'}</strong>
            <small>{user ? user.email : 'Bez konta'}</small>
          </div>
          <button
            type="button"
            className="profile-action"
            onClick={user ? onLogout : onLogin}
            aria-label={user ? 'Wyloguj' : 'Zaloguj'}
          >
            {user ? <LogOut size={16} /> : <ArrowRight size={16} />}
          </button>
        </div>
      </div>
    </aside>
  )
}

function VariantCard({
  variant, selected, onSelect, onNotify,
}: {
  variant: Variant
  selected: boolean
  onSelect: () => void
  onNotify: (type: ToastType, message: string) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const [copied, setCopied] = useState(false)

  const copy = async () => {
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error('Kopiowanie do schowka jest niedostępne w tej przeglądarce.')
      }
      await navigator.clipboard.writeText(variant.content)
      setCopied(true)
      onNotify('success', `Skopiowano wariant „${variant.name}” do schowka.`)
      window.setTimeout(() => setCopied(false), 1200)
    } catch (err) {
      onNotify('error', `Nie udało się skopiować wariantu: ${errMsg(err)}`)
    }
  }

  return (
    <article className={`variant ${selected ? 'selected featured' : ''}`}>
      <div className="variant-top">
        <div>
          <div className="variant-title">{variant.name}{selected && <span className="recommended">WYBRANY</span>}</div>
          <p>{variant.explanation}</p>
        </div>
        <button
          type="button"
          className="icon-button"
          onClick={() => setExpanded(!expanded)}
          aria-expanded={expanded}
          aria-label={expanded ? 'Zwiń treść wariantu' : 'Rozwiń treść wariantu'}
        >
          {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        </button>
      </div>
      <div className={`variant-text ${expanded ? 'expanded' : ''}`}>{variant.content}</div>
      <div className="variant-actions">
        <button type="button" className="secondary-button" onClick={copy}>
          {copied ? <Check size={14} /> : <Copy size={14} />} {copied ? 'Skopiowano' : 'Kopiuj'}
        </button>
        <button type="button" className="use-button" onClick={onSelect}>
          Użyj tego wariantu <ArrowRight size={14} />
        </button>
      </div>
    </article>
  )
}

function AuthView({
  initialMode = 'login',
  onModeChange,
  onSuccess,
  onCancel,
  onHome,
  onNotify,
}: {
  initialMode?: AuthMode
  onModeChange?: (mode: AuthMode) => void
  onSuccess: (user: User) => void
  onCancel: () => void
  onHome: () => void
  onNotify: (type: ToastType, message: string) => void
}) {
  const [mode, setMode] = useState<AuthMode>(initialMode)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [displayName, setDisplayName] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [forgotMessage, setForgotMessage] = useState('')

  useEffect(() => {
    setMode(initialMode)
    setError('')
    setForgotMessage('')
  }, [initialMode])

  const switchMode = (nextMode: AuthMode) => {
    setMode(nextMode)
    setError('')
    setForgotMessage('')
    onModeChange?.(nextMode)
  }

  const rules = evaluatePasswordRules(password, password, '', email)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError('')

    if (mode === 'forgot') {
      const cleanedEmail = email.trim()
      if (!cleanedEmail) {
        setError('Podaj adres e-mail powiązany z kontem.')
        return
      }
      setLoading(true)
      try {
        const res = await api.forgotPassword({ email: cleanedEmail })
        setForgotMessage(res.message)
        onNotify('success', 'Wysłano instrukcję resetowania hasła.')
      } catch (err) {
        setError(errMsg(err))
      } finally {
        setLoading(false)
      }
      return
    }

    if (mode === 'register') {
      if (!rules.minLength || !rules.maxBytes || !rules.hasLower || !rules.hasUpper || !rules.hasDigitOrSymbol) {
        setError('Hasło musi mieć 8–72 bajtów oraz zawierać małą literę, wielką literę i cyfrę lub znak specjalny.')
        return
      }
      if (!rules.notSameAsEmail) {
        setError('Hasło nie może być identyczne z adresem e-mail.')
        return
      }
    }

    setLoading(true)
    try {
      await (mode === 'login'
        ? api.login({ email, password })
        : api.register({ email, password, display_name: displayName }))
      const session = await api.session()
      if (!session.authenticated || !session.user) {
        throw new Error('Logowanie nie utrwaliło sesji. Odśwież stronę i spróbuj ponownie.')
      }
      onNotify('success', mode === 'login' ? 'Zalogowano pomyślnie.' : 'Konto zostało utworzone.')
      onSuccess(session.user)
    } catch (err) {
      setError(errMsg(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="page-wrap">
      <header className="topbar">
        <div className="breadcrumbs">
          <Logo onHome={onHome} compact />
          <ChevronRight size={14} />
          <strong>{mode === 'forgot' ? 'Resetowanie hasła' : mode === 'register' ? 'Rejestracja' : 'Logowanie'}</strong>
        </div>
        <button type="button" className="text-button" onClick={onCancel}>Wróć</button>
      </header>
      <form className="auth-card" onSubmit={submit}>
        <h1>
          {mode === 'forgot'
            ? 'Nie pamiętasz hasła?'
            : mode === 'login'
              ? 'Zaloguj się'
              : 'Utwórz konto'}
        </h1>
        <p>
          {mode === 'forgot'
            ? 'Podaj swój adres e-mail. Jeśli jest powiązany z kontem, wyślemy jednorazowy link oraz kod do ustawienia nowego hasła.'
            : 'Zaloguj się, aby zapisywać historię promptów, warianty oraz wyniki porównań.'}
        </p>

        {mode === 'register' && (
          <label>Imię lub nazwa
            <input
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              required
              minLength={2}
              maxLength={120}
              autoComplete="name"
            />
          </label>
        )}

        <label>E-mail
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            autoComplete="email"
          />
        </label>

        {mode !== 'forgot' && (
          <label>Hasło
            <div className="password-field-wrap">
              <input
                type={showPassword ? 'text' : 'password'}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                minLength={8}
                maxLength={128}
                autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              />
              <button
                type="button"
                className="password-toggle-btn"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? 'Ukryj hasło' : 'Pokaż hasło'}
              >
                {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
          </label>
        )}

        {mode === 'login' && (
          <div className="auth-forgot-row">
            <button
              type="button"
              className="auth-link-button"
              onClick={() => switchMode('forgot')}
            >
              Nie pamiętasz hasła?
            </button>
          </div>
        )}

        {mode === 'register' && (
          <div className="password-rules" style={{ marginBottom: 14 }}>
            <span className={`password-rule ${rules.minLength && rules.maxBytes ? 'ok' : 'pending'}`}>
              {rules.minLength && rules.maxBytes ? <Check size={13} /> : <Info size={13} />} Min. 8 znaków (maks. 72 B)
            </span>
            <span className={`password-rule ${rules.hasLower && rules.hasUpper ? 'ok' : 'pending'}`}>
              {rules.hasLower && rules.hasUpper ? <Check size={13} /> : <Info size={13} />} Mała i wielka litera
            </span>
            <span className={`password-rule ${rules.hasDigitOrSymbol ? 'ok' : 'pending'}`}>
              {rules.hasDigitOrSymbol ? <Check size={13} /> : <Info size={13} />} Cyfra lub znak specjalny
            </span>
          </div>
        )}

        {error && <div className="error-banner" role="alert"><AlertCircle size={16} /><span>{error}</span></div>}

        {forgotMessage && (
          <div className="success-banner" role="status">
            <CheckCircle2 size={16} style={{ flex: 'none', marginTop: 1 }} />
            <div>
              <span>{forgotMessage}</span>
              <div style={{ marginTop: 8 }}>
                <a className="secondary-button" href="/reset-password">
                  Mam już kod resetowania
                </a>
              </div>
            </div>
          </div>
        )}

        <button className="primary-button" type="submit" disabled={loading} style={{ width: '100%' }}>
          {loading
            ? 'Proszę czekać…'
            : mode === 'forgot'
              ? 'Wyślij instrukcję resetu hasła'
              : mode === 'login'
                ? 'Zaloguj'
                : 'Zarejestruj'}
        </button>

        <div className="auth-switch">
          {mode === 'forgot' ? (
            <>Pamiętasz hasło? <button type="button" onClick={() => switchMode('login')}>Wróć do logowania</button></>
          ) : mode === 'login' ? (
            <>Nie masz konta? <button type="button" onClick={() => switchMode('register')}>Zarejestruj się</button></>
          ) : (
            <>Masz już konto? <button type="button" onClick={() => switchMode('login')}>Zaloguj się</button></>
          )}
        </div>
      </form>
    </div>
  )
}

function Landing({
  onEnter, onAuth, notice, user,
}: {
  onEnter: (seed?: { prompt: string; category: string }) => void
  onAuth: (initialMode?: 'login' | 'register') => void
  notice?: string
  user: User | null
}) {
  const [prompt, setPrompt] = useState('')
  const [category, setCategory] = useState('')
  const [categoryError, setCategoryError] = useState('')

  const startWithPrompt = () => {
    if (!CATEGORIES.includes(category)) {
      setCategoryError('Wybierz kategorię przed przejściem do następnego kroku.')
      return
    }
    setCategoryError('')
    onEnter({ prompt, category })
  }

  return (
    <div className="landing">
      <header className="landing-nav">
        <Logo />
        <nav aria-label="Nawigacja strony głównej">
          <a href="#how">Jak to działa</a>
          <a href="#features">Możliwości</a>
          <a href="#examples">Przykład</a>
        </nav>
        <div className="landing-actions">
          {!user && (
            <>
              <button type="button" className="text-button landing-login-button" onClick={() => onAuth('login')}>
                Zaloguj się
              </button>
              <button type="button" className="secondary-button" onClick={() => onAuth('register')}>
                Zarejestruj się
              </button>
            </>
          )}
          <button type="button" className="primary-button" onClick={() => onEnter()}>
            {user ? 'Przejdź do Dashboardu' : 'Otwórz workspace'} <ArrowRight size={15} />
          </button>
        </div>
      </header>
      <main className="landing-main">
        {notice && (
          <div className="success-banner" role="status" style={{ textAlign: 'left' }}>
            {notice}
          </div>
        )}
        <span className="landing-kicker"><Sparkles size={14} /> PRZEMYŚLANE PROMPTY, LEPSZE REZULTATY</span>
        <h1>Lepsze prompty.<br /><em>Lepsze odpowiedzi.</em></h1>
        <p className="landing-subtitle">
          PromptLab pomaga zamieniać niejasne szkice w precyzyjne instrukcje dla modeli AI.
          Analiza i warianty powstają przez backend z Google Gemini — nie są hardcodowane.
        </p>
        <div className="landing-editor">
          <div className="landing-editor-head">
            <span>Twój szkic promptu</span>
            <span className="landing-demo">{user ? 'KONTO AKTYWNE' : 'TRYB GOŚCIA'}</span>
          </div>
          <textarea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            aria-label="Szkic promptu"
            placeholder="Np. Napisz maila do klienta z prośbą o akceptację wyceny projektu…"
          />
          <div className="landing-editor-foot">
            <select
              value={category}
              required
              aria-label="Kategoria promptu"
              aria-invalid={Boolean(categoryError)}
              aria-describedby={categoryError ? 'landing-category-error' : undefined}
              onChange={(e) => { setCategory(e.target.value); setCategoryError('') }}
            >
              <option value="">Wybierz kategorię</option>
              {CATEGORIES.map((c) => <option key={c}>{c}</option>)}
            </select>
            <button type="button" className="primary-button" onClick={startWithPrompt}>
              Ulepsz prompt <Wand2 size={15} />
            </button>
          </div>
          {categoryError && <div id="landing-category-error" className="error-banner" role="alert">{categoryError}</div>}
        </div>
        <div className="info-banner" style={{ maxWidth: 690, margin: '16px auto 0', textAlign: 'left' }}>
          W trybie gościa możesz przejść pełny workflow. Historia i eksperymenty zapisują się dopiero po zalogowaniu.
        </div>
        <div className="transform" id="examples">
          <div>
            <span>SŁABY PROMPT</span>
            <p>„Napisz ciekawy post o produktywności”</p>
          </div>
          <ArrowRight size={18} />
          <div className="transform-good">
            <span>LEPSZY PROMPT</span>
            <p>„Napisz 5 praktycznych wskazówek dla menedżerów… z przykładem i CTA.”</p>
          </div>
        </div>
        <div id="how" className="steps">
          <div><b>01</b><strong>Wklej szkic</strong><span>Nie musisz wiedzieć, od czego zacząć.</span></div>
          <div><b>02</b><strong>Doprecyzuj cel</strong><span>Odpowiedz na kilka prostych pytań.</span></div>
          <div id="features"><b>03</b><strong>Porównaj wyniki</strong><span>Wybierz wariant, który działa najlepiej.</span></div>
        </div>
      </main>
      <footer>
        <Logo />
        <span>© 2026 PromptLab. Nie dodawaj haseł ani wrażliwych danych osobowych.</span>
        <span>Stworzone z myślą o lepszej pracy z AI.</span>
      </footer>
    </div>
  )
}

function Dashboard({
  user, seed, restoredSession, onNeedAuth, onTestPrompt, onHome, onNotify,
}: {
  user: User | null
  seed?: { prompt: string; category: string } | null
  restoredSession?: SessionDetail | null
  onNeedAuth: () => void
  onTestPrompt: (variants: Variant[], activeVariant: Variant) => void
  onHome: () => void
  onNotify: (type: ToastType, message: string) => void
}) {
  const savedAnalysis = parseSavedJson<AnalysisResult>(restoredSession?.analysis_json || null)
  const rawSavedAnswers = parseSavedJson<{ question: string; answer: string }[]>(restoredSession?.clarifying_json || null)
  const savedAnswers = Array.isArray(rawSavedAnswers) ? rawSavedAnswers : null
  const savedEvaluation = parseSavedJson<SavedDashboardEvaluation>(restoredSession?.evaluation_json || null)

  const initialVariantIds: Partial<Record<Variant['style'], number>> = {}
  const baseSavedVariants: Variant[] = []
  for (const v of restoredSession?.variants || []) {
    if (hasVariantStyle(v)) {
      initialVariantIds[v.style] = v.id
      const { id: _id, ...variantData } = v
      baseSavedVariants.push(variantData)
    }
  }

  const savedVariants: Variant[] = baseSavedVariants.map((variant) => {
    if (
      savedEvaluation?.refined_style === variant.style &&
      typeof savedEvaluation.improved_prompt === 'string' &&
      savedEvaluation.improved_prompt.trim()
    ) {
      return { ...variant, content: savedEvaluation.improved_prompt }
    }
    return variant
  })

  const selectedStyle = restoredSession?.variants.find((variant) => variant.id === restoredSession?.selected_variant_id)?.style
  const initialSelected = savedVariants.find((variant) => variant.style === selectedStyle)
    || savedVariants[1]
    || savedVariants[0]
    || null
  const initialModified = new Set<Variant['style']>()
  if (
    savedEvaluation?.refined_style &&
    typeof savedEvaluation.improved_prompt === 'string' &&
    savedEvaluation.improved_prompt.trim()
  ) {
    initialModified.add(savedEvaluation.refined_style)
  }

  const hasSavedScores = Boolean(savedEvaluation?.scores && savedEvaluation.scores.length > 0)

  const [prompt, setPrompt] = useState(restoredSession?.original_prompt || seed?.prompt || '')
  const [category, setCategory] = useState(restoredSession?.category || seed?.category || '')
  const [context, setContext] = useState(restoredSession?.context || '')
  const [analysis, setAnalysis] = useState<AnalysisResult | null>(savedAnalysis)
  const [answers, setAnswers] = useState<string[]>(savedAnswers?.map((answer) => answer.answer) || [])
  const [skippedQuestions, setSkippedQuestions] = useState(false)
  const [variants, setVariants] = useState<Variant[]>(savedVariants)
  const [selected, setSelected] = useState<Variant | null>(initialSelected)
  const [variantIdsByStyle, setVariantIdsByStyle] = useState<Partial<Record<Variant['style'], number>>>(initialVariantIds)
  const [modifiedStyles, setModifiedStyles] = useState<Set<Variant['style']>>(initialModified)
  const [showComparison, setShowComparison] = useState(hasSavedScores)
  const [copiedSelected, setCopiedSelected] = useState(false)
  const [scores, setScores] = useState<EvalScore[] | null>(hasSavedScores ? savedEvaluation!.scores! : null)
  const [evaluatedPrompt, setEvaluatedPrompt] = useState<string | null>(
    hasSavedScores ? (savedEvaluation?.improved_prompt || initialSelected?.content || null) : null,
  )
  const [disclaimer, setDisclaimer] = useState(savedEvaluation?.disclaimer || '')
  const [loading, setLoading] = useState('')
  const [error, setError] = useState('')
  const [sessionId, setSessionId] = useState<number | null>(restoredSession?.id || null)

  const reportError = (err: unknown) => {
    const msg = errMsg(err)
    setError(msg)
    if (msg === GEMINI_UNAVAILABLE_MESSAGE) {
      onNotify('error', GEMINI_UNAVAILABLE_MESSAGE)
    }
  }

  const syncVariantIdsFromDetail = (detail: SessionDetail): Partial<Record<Variant['style'], number>> => {
    const mapped: Partial<Record<Variant['style'], number>> = {}
    for (const v of detail.variants) {
      if (isVariantStyle(v.style)) {
        mapped[v.style] = v.id
      }
    }
    setVariantIdsByStyle(mapped)
    return mapped
  }

  const persistSessionProgress = async (
    targetSessionId: number,
    targetStyle: Variant['style'],
    idsMap: Partial<Record<Variant['style'], number>>,
    payload: { evaluation_json?: string },
  ) => {
    if (!user) return
    const variantId = idsMap[targetStyle]
    try {
      const updated = await api.updateHistory(targetSessionId, {
        ...(variantId ? { selected_variant_id: variantId } : {}),
        ...payload,
      })
      syncVariantIdsFromDetail(updated)
    } catch (saveErr) {
      if (saveErr instanceof ApiError && saveErr.status === 401) {
        onNeedAuth()
      } else {
        onNotify('warning', `Nie udało się zaktualizować zapisanej sesji: ${errMsg(saveErr)}`)
      }
    }
  }

  const analyze = async () => {
    if (!CATEGORIES.includes(category)) {
      setError('Wybierz kategorię przed przejściem do następnego kroku.')
      return
    }
    if (!prompt.trim() || loading) return
    setLoading('analyze')
    setError('')
    setSessionId(null)
    setVariantIdsByStyle({})
    setVariants([])
    setSelected(null)
    setModifiedStyles(new Set())
    setShowComparison(false)
    setScores(null)
    setEvaluatedPrompt(null)
    setSkippedQuestions(false)
    try {
      const result = await api.analyze({ prompt, category, context: context || undefined })
      setAnalysis(result)
      setAnswers(result.clarifying_questions.map(() => ''))
    } catch (err) {
      reportError(err)
      setAnalysis(null)
    } finally {
      setLoading('')
    }
  }

  const generate = async (skip = false) => {
    if (!CATEGORIES.includes(category)) {
      setError('Wybierz kategorię przed przejściem do następnego kroku.')
      return
    }
    if (!analysis || loading) return
    setLoading('generate')
    setError('')
    setSkippedQuestions(skip)
    try {
      const payloadAnswers = skip
        ? []
        : analysis.clarifying_questions.map((q, i) => ({ question: q, answer: answers[i] || '' }))
      const result = await api.generate({
        prompt,
        category,
        context: context || undefined,
        answers: payloadAnswers,
        save: Boolean(user),
      })
      const defaultSelected = result.variants[1] || result.variants[0] || null
      setVariants(result.variants)
      setSelected(defaultSelected)
      setModifiedStyles(new Set())
      setShowComparison(false)
      setCopiedSelected(false)
      setScores(null)
      setEvaluatedPrompt(null)
      setSessionId(result.session_id)

      if (user && result.session_id) {
        try {
          const detail = await api.getHistory(result.session_id)
          const mappedIds = syncVariantIdsFromDetail(detail)
          if (defaultSelected) {
            await persistSessionProgress(result.session_id, defaultSelected.style, mappedIds, {})
          }
        } catch {
          // Non-blocking metadata sync
        }
      } else if (user && !result.session_id) {
        try {
          const saved = await api.createHistory({
            original_prompt: prompt,
            category,
            context: context || undefined,
            analysis_json: JSON.stringify(analysis),
            clarifying_json: JSON.stringify(payloadAnswers),
            variants: result.variants,
            selected_variant_index: 1,
          })
          setSessionId(saved.id)
          syncVariantIdsFromDetail(saved)
        } catch (saveErr) {
          if (saveErr instanceof ApiError && saveErr.status === 401) {
            setError('')
            onNeedAuth()
          } else {
            setError(`Warianty wygenerowano, ale zapis historii nie powiódł się: ${errMsg(saveErr)}`)
          }
        }
      }
    } catch (err) {
      reportError(err)
    } finally {
      setLoading('')
    }
  }

  const refine = async (action: 'skroc' | 'formalny' | 'ograniczenia' | 'halucynacje') => {
    if (!selected || loading) return
    setLoading('refine')
    setError('')
    try {
      const result = await api.refine({ prompt: selected.content, action })
      const updated = { ...selected, content: result.content }
      setSelected(updated)
      setVariants((prev) => prev.map((v) => (v.style === selected.style ? updated : v)))
      setModifiedStyles((prev) => new Set(prev).add(selected.style))
      setCopiedSelected(false)
      setScores(null)
      setEvaluatedPrompt(null)
      onNotify('success', 'Zastosowano szybką poprawkę.')

      if (user && sessionId) {
        const serializedProgress = JSON.stringify({
          scores: [],
          disclaimer: '',
          improved_prompt: result.content,
          refined_style: selected.style,
        } satisfies SavedDashboardEvaluation)
        await persistSessionProgress(sessionId, selected.style, variantIdsByStyle, {
          evaluation_json: serializedProgress,
        })
      }
    } catch (err) {
      reportError(err)
    } finally {
      setLoading('')
    }
  }

  const evaluate = async () => {
    if (!selected || loading) return
    const promptToEvaluate = selected.content
    const activeStyle = selected.style
    const activeIsModified = modifiedStyles.has(activeStyle)
    setShowComparison(true)
    setLoading('evaluate')
    setError('')
    try {
      const result = await api.evaluate({ original_prompt: prompt, improved_prompt: promptToEvaluate })
      setScores(result.scores)
      setDisclaimer(result.disclaimer)
      setEvaluatedPrompt(promptToEvaluate)

      if (user && sessionId) {
        const serializedEval = JSON.stringify({
          scores: result.scores,
          disclaimer: result.disclaimer,
          improved_prompt: promptToEvaluate,
          ...(activeIsModified ? { refined_style: activeStyle } : {}),
        } satisfies SavedDashboardEvaluation)
        await persistSessionProgress(sessionId, activeStyle, variantIdsByStyle, {
          evaluation_json: serializedEval,
        })
      }
    } catch (err) {
      setScores(null)
      reportError(err)
    } finally {
      setLoading('')
    }
  }

  const hasCurrentEvaluation = Boolean(selected && scores !== null && evaluatedPrompt === selected.content)
  const isModified = Boolean(selected && modifiedStyles.has(selected.style))
  const needsReevaluation = Boolean(selected && isModified && evaluatedPrompt !== null && evaluatedPrompt !== selected.content)
  const evaluationButtonLabel = loading === 'evaluate'
    ? 'Ocenianie…'
    : hasCurrentEvaluation
      ? showComparison ? 'Ukryj porównanie i ocenę' : 'Pokaż porównanie i ocenę'
      : needsReevaluation ? 'Oceń ponownie' : 'Porównaj i oceń przez model'
  const handleEvaluationAction = () => {
    if (hasCurrentEvaluation) {
      setShowComparison((visible) => !visible)
    } else {
      void evaluate()
    }
  }

  const selectVariant = (variant: Variant) => {
    setSelected(variant)
    setShowComparison(false)
    setCopiedSelected(false)
    setScores(null)
    setEvaluatedPrompt(null)

    if (user && sessionId) {
      const variantWasModified = modifiedStyles.has(variant.style)
      const serializedSelection = variantWasModified
        ? JSON.stringify({
            scores: [],
            disclaimer: '',
            improved_prompt: variant.content,
            refined_style: variant.style,
          } satisfies SavedDashboardEvaluation)
        : ''
      void persistSessionProgress(sessionId, variant.style, variantIdsByStyle, {
        evaluation_json: serializedSelection,
      })
    }
  }

  const copySelectedPrompt = async () => {
    if (!selected) return
    setError('')
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error('Kopiowanie do schowka jest niedostępne w tej przeglądarce.')
      }
      await navigator.clipboard.writeText(selected.content)
      setCopiedSelected(true)
      onNotify('success', 'Skopiowano aktywny prompt do schowka.')
      window.setTimeout(() => setCopiedSelected(false), 1200)
    } catch (err) {
      const message = `Nie udało się skopiować promptu: ${errMsg(err)}`
      setError(message)
      onNotify('error', message)
    }
  }

  const issueFeedback = analysis?.issues.reduce<string[]>((items, issue) => {
    const detail = issue.detail.trim()
    if (!detail) return items
    const area = issue.area.trim()
    items.push(area ? `${area}: ${detail}` : detail)
    return items
  }, []).join(' · ') || ''

  const pairAverages = computeValidPairAverages(scores)

  return (
    <div className="page-wrap">
      <header className="topbar">
        <div className="breadcrumbs">
          <Logo onHome={onHome} compact />
          <ChevronRight size={14} />
          <strong>Dashboard</strong>
        </div>
        {!user && <button type="button" className="text-button" onClick={onNeedAuth}>Zaloguj, aby zapisać historię <ArrowRight size={14} /></button>}
      </header>
      <main className="dashboard">
        <div className="page-intro">
          <div>
            <span className="eyebrow">WORKSPACE / DASHBOARD</span>
            <h1>Ulepsz swój prompt</h1>
            <p>Zacznij od szkicu. PromptLab pomoże doprecyzować cel i wybrać najlepszą formę.</p>
          </div>
          <span className="status"><span className="status-dot" /> {user ? 'Zalogowano' : 'Gość'}</span>
        </div>

        <section className="editor-card">
          <div className="section-head">
            <div><span className="eyebrow">01 / PUNKT WYJŚCIA</span><h2>Twój oryginalny prompt</h2></div>
            <span className="char-count">{prompt.length} / 12000</span>
          </div>
          <textarea
            value={prompt}
            maxLength={12000}
            onChange={(e) => setPrompt(e.target.value)}
            aria-label="Oryginalny prompt"
            className="prompt-textarea"
            placeholder="Wpisz lub wklej prompt…"
          />
          <div className="editor-options">
            <label>Kategoria
              <select
                value={category}
                required
                aria-invalid={Boolean(error && !CATEGORIES.includes(category))}
                onChange={(e) => { setCategory(e.target.value); setError('') }}
              >
                <option value="">Wybierz kategorię</option>
                {CATEGORIES.map((c) => <option key={c}>{c}</option>)}
              </select>
            </label>
            <label className="context-field">Kontekst <span>(opcjonalnie)</span>
              <input value={context} onChange={(e) => setContext(e.target.value)} placeholder="Np. dla małego zespołu SaaS" maxLength={4000} />
            </label>
          </div>
          <div className="privacy"><Info size={14} /> Nie dodawaj haseł ani wrażliwych danych osobowych.</div>
          <button type="button" className="primary-button" onClick={analyze} disabled={Boolean(loading) || !prompt.trim()}>
            <Wand2 size={16} /> {loading === 'analyze' ? 'Analizuję…' : 'Analizuj prompt'} <ArrowRight size={15} />
          </button>
        </section>

        {error && error !== GEMINI_UNAVAILABLE_MESSAGE && <div className="error-banner" role="alert">{error}</div>}

        {analysis && (
          <>
            <section className="analysis">
              <div className="analysis-icon"><Lightbulb size={17} /></div>
              <div>
                <strong>Co można doprecyzować?</strong>
                <p>{analysis.summary}</p>
                {issueFeedback && <p style={{ marginTop: 8 }}>{issueFeedback}</p>}
              </div>
              <span className="analysis-score">{analysis.issues.length || analysis.missing_context.length} obszary</span>
            </section>

            <section className="questions">
              <div className="section-head compact">
                <div><span className="eyebrow">02 / DOPRECYZOWANIE</span><h2>Odpowiedz na kilka pytań</h2></div>
                <button type="button" className="skip-button" onClick={() => generate(true)} disabled={Boolean(loading)}>
                  Pomiń krok <X size={14} />
                </button>
              </div>
              <div className="question-grid">
                {analysis.clarifying_questions.map((q, i) => (
                  <label className="question-card" key={`${i}-${q}`}>
                    <span className="question-number">PYTANIE {String(i + 1).padStart(2, '0')}</span>
                    <span className="question-text">{q}</span>
                    <input
                      className="form-control"
                      value={answers[i] || ''}
                      onChange={(e) => setAnswers((prev) => prev.map((a, idx) => (idx === i ? e.target.value : a)))}
                      placeholder="Wpisz odpowiedź…"
                      aria-label={`Odpowiedź: ${q}`}
                    />
                  </label>
                ))}
              </div>
              <div className="question-actions">
                <button type="button" className="primary-button" onClick={() => generate(false)} disabled={Boolean(loading)}>
                  {loading === 'generate' ? 'Generuję warianty…' : 'Generuj 3 warianty'}
                </button>
                {skippedQuestions && <p className="loading-inline">Pytania pominięte — warianty oparte tylko na oryginalnym prompcie.</p>}
              </div>
            </section>
          </>
        )}

        {variants.length > 0 && (
          <section className="variants">
            <div className="section-head compact">
              <div><span className="eyebrow">03 / WYNIK</span><h2>Wybierz najlepszy wariant</h2></div>
              {sessionId && <span className="demo-label">ZAPISANO #{sessionId}</span>}
            </div>
            <div className="variant-grid">
              {variants.map((v) => (
                <VariantCard
                  key={v.style}
                  variant={v}
                  selected={selected?.style === v.style}
                  onSelect={() => selectVariant(v)}
                  onNotify={onNotify}
                />
              ))}
            </div>
          </section>
        )}

        {selected && (
          <section className="active-prompt-workspace">
            <div className="active-prompt-header">
              <div className="active-prompt-heading">
                <span className="eyebrow">04 / AKTYWNY PROMPT</span>
                <h2>Aktywny prompt i szybkie poprawki</h2>
                <span className="active-prompt-badge">
                  {isModified ? `Zmodyfikowany wariant · ${selected.name}` : `Aktywny wariant: ${selected.name}`}
                </span>
              </div>
              <div className="active-prompt-actions">
                <button type="button" className="secondary-button" onClick={copySelectedPrompt}>
                  {copiedSelected ? <Check size={14} /> : <Copy size={14} />}
                  {copiedSelected ? 'Skopiowano prompt' : 'Kopiuj prompt'}
                </button>
                <button type="button" className="secondary-button" onClick={() => onTestPrompt(variants, selected)}>
                  <TestTube2 size={14} /> Przetestuj w Testach promptów
                </button>
                <button
                  type="button"
                  className="refine-button"
                  aria-expanded={showComparison}
                  onClick={handleEvaluationAction}
                  disabled={loading === 'evaluate'}
                >
                  <Zap size={14} /> {evaluationButtonLabel}
                </button>
              </div>
            </div>

            <div className="active-prompt-display">
              <span className="compare-label">{isModified ? 'PROMPT PO POPRAWKACH' : 'PEŁNY TEKST AKTYWNEGO PROMPTU'}</span>
              <div className="active-prompt-content">{selected.content}</div>
            </div>

            {showComparison && (
              <div className="active-prompt-comparison">
                <div className="active-prompt-comparison-card">
                  <span className="compare-label">ORYGINALNY PROMPT</span>
                  <div className="active-prompt-content">{prompt}</div>
                  {scores && scores.length > 0 && (
                    <div className="active-prompt-score">
                      <span>Ocena oryginału ({pairAverages.originalCount}/{scores.length})</span>
                      <strong>{pairAverages.originalAvg !== null ? `${pairAverages.originalAvg.toFixed(1)} / 10` : 'Brak danych'}</strong>
                    </div>
                  )}
                </div>
                <div className="active-prompt-comparison-card">
                  <span className="compare-label">{isModified ? 'ZMODYFIKOWANY PROMPT' : selected.name.toUpperCase()}</span>
                  <div className="active-prompt-content">{selected.content}</div>
                  {scores && scores.length > 0 && (
                    <div className="active-prompt-score">
                      <span>Ocena aktywnego promptu ({pairAverages.improvedCount}/{scores.length})</span>
                      <strong>{pairAverages.improvedAvg !== null ? `${pairAverages.improvedAvg.toFixed(1)} / 10` : 'Brak danych'}</strong>
                    </div>
                  )}
                </div>
              </div>
            )}

            {showComparison && scores && scores.length > 0 && (
              <div className="info-banner" style={{ marginTop: 14 }}>
                <div>
                  {disclaimer || 'Oceny są szacunkami modelu AI, nie obiektywnymi pomiarami.'}
                  <ul style={{ margin: '8px 0 0', paddingLeft: 18 }}>
                    {scores.map((s) => (
                      <li key={s.criterion}>{s.criterion}: {s.original} → {s.improved}{s.note ? ` — ${s.note}` : ''}</li>
                    ))}
                  </ul>
                </div>
              </div>
            )}

            {showComparison && scores && scores.length === 0 && (
              <div className="warning-banner" role="status" style={{ marginTop: 14 }}>
                <AlertTriangle size={16} style={{ flex: 'none', marginTop: 1 }} />
                <span>
                  Model nie zwrócił szczegółowych ocen dla poszczególnych kryteriów. Spróbuj uruchomić ocenę ponownie lub doprecyzuj treść promptu.
                </span>
              </div>
            )}

            <section className="quick-refinements">
              <div className="quick-refinements-head">
                <div>
                  <h3>Szybkie poprawki</h3>
                  <p>Wybierz zmianę — zaktualizowany tekst pojawi się powyżej.</p>
                </div>
                {loading === 'refine' && <span className="loading-inline" role="status">Aktualizuję aktywny prompt…</span>}
              </div>
              <div className="quick-refinement-grid">
                <button type="button" className="quick-refinement-card" disabled={Boolean(loading)} onClick={() => refine('skroc')}>
                  <Wand2 size={17} />
                  <span><strong>Skróć</strong><small>Usuwa zbędne słowa i zostawia samą esencję polecenia</small></span>
                </button>
                <button type="button" className="quick-refinement-card" disabled={Boolean(loading)} onClick={() => refine('formalny')}>
                  <CheckCircle2 size={17} />
                  <span><strong>Zmień ton na formalny</strong><small>Nadaje profesjonalny, biznesowy styl wypowiedzi</small></span>
                </button>
                <button type="button" className="quick-refinement-card" disabled={Boolean(loading)} onClick={() => refine('ograniczenia')}>
                  <Lightbulb size={17} />
                  <span><strong>Dodaj ograniczenia</strong><small>Doprecyzowuje format, długość i zasady odpowiedzi</small></span>
                </button>
                <button type="button" className="quick-refinement-card" disabled={Boolean(loading)} onClick={() => refine('halucynacje')}>
                  <ShieldCheck size={17} />
                  <span><strong>Ogranicz ryzyko halucynacji</strong><small>Wymusza trzymanie się faktów i zgłaszanie braku danych</small></span>
                </button>
              </div>
            </section>
          </section>
        )}
      </main>
    </div>
  )
}

function ExamplesPage({
  onUse,
  onHome,
}: {
  onUse: (prompt: string, category: string) => void
  onHome: () => void
}) {
  const [items, setItems] = useState<Example[]>([])
  const [q, setQ] = useState('')
  const [category, setCategory] = useState('Wszystkie')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    setLoading(true)
    api.examples({ q: q || undefined, category: category === 'Wszystkie' ? undefined : category })
      .then(setItems)
      .catch((e) => setError(errMsg(e)))
      .finally(() => setLoading(false))
  }, [q, category])

  return (
    <div className="page-wrap">
      <header className="topbar">
        <div className="breadcrumbs">
          <Logo onHome={onHome} compact />
          <ChevronRight size={14} />
          <strong>Przykłady</strong>
        </div>
      </header>
      <main className="subpage">
        <div className="page-intro">
          <div>
            <span className="eyebrow">WORKSPACE</span>
            <h1>Przykłady</h1>
            <p>Zobacz, jak mała zmiana potrafi znacząco poprawić odpowiedź.</p>
          </div>
        </div>
        <div className="library">
          <div className="library-tools">
            <div className="search-box">
              <Search size={16} aria-hidden="true" />
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Szukaj przykładów…"
                aria-label="Szukaj przykładów"
              />
            </div>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              aria-label="Filtruj przykłady według kategorii"
            >
              <option>Wszystkie</option>
              {[...new Set(items.map((i) => i.category).concat(CATEGORIES))].map((c) => <option key={c}>{c}</option>)}
            </select>
          </div>
          {error && <div className="error-banner" role="alert">{error}</div>}
          {loading && <p className="loading-inline">Ładowanie…</p>}
          {!loading && items.length === 0 && <div className="empty-state">Brak przykładów dla wybranych filtrów.</div>}
          {items.map((e, i) => (
            <div className="library-row" key={e.id}>
              <div className="row-number">{String(i + 1).padStart(2, '0')}</div>
              <div className="row-content">
                <div><strong>{e.title}</strong><span className="category">{e.category}</span></div>
                <p>{e.description} — „{e.weak_prompt}”</p>
              </div>
              <div className="library-row-actions">
                <button type="button" className="secondary-button" onClick={() => onUse(e.weak_prompt, e.category)}>
                  Wypróbuj <ArrowRight size={14} />
                </button>
              </div>
            </div>
          ))}
        </div>
      </main>
    </div>
  )
}

function HistoryPage({
  user,
  onOpen,
  onNeedAuth,
  onHome,
  onNotify,
}: {
  user: User | null
  onOpen: (session: SessionDetail) => void
  onNeedAuth: () => void
  onHome: () => void
  onNotify: (type: ToastType, message: string) => void
}) {
  const [items, setItems] = useState<SessionSummary[]>([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [openingId, setOpeningId] = useState<number | null>(null)
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)

  const load = () => {
    if (!user) return
    setLoading(true)
    setError('')
    api.listHistory()
      .then(setItems)
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) {
          setError('')
          onNeedAuth()
          return
        }
        setError(errMsg(e))
      })
      .finally(() => setLoading(false))
  }

  useEffect(load, [user])

  const openSession = async (id: number) => {
    setOpeningId(id)
    setError('')
    try {
      onOpen(await api.getHistory(id))
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        onNeedAuth()
        return
      }
      setError(`Nie udało się otworzyć zapisanej sesji: ${errMsg(e)}`)
    } finally {
      setOpeningId(null)
    }
  }

  const handleDeleteSession = async (id: number) => {
    if (deletingId !== null) return
    setDeletingId(id)
    setError('')
    try {
      await api.deleteHistory(id)
      setConfirmDeleteId(null)
      onNotify('success', 'Sesja została usunięta z historii.')
      load()
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        onNeedAuth()
        return
      }
      const msg = `Nie udało się usunąć sesji: ${errMsg(e)}`
      setError(msg)
      onNotify('error', msg)
    } finally {
      setDeletingId(null)
    }
  }

  if (!user) {
    return (
      <div className="page-wrap">
        <header className="topbar">
          <div className="breadcrumbs">
            <Logo onHome={onHome} compact />
            <ChevronRight size={14} />
            <strong>Historia</strong>
          </div>
        </header>
        <main className="subpage">
          <div className="empty-state">
            Historia jest dostępna po zalogowaniu.
            <div style={{ marginTop: 14 }}><button type="button" className="primary-button" onClick={onNeedAuth}>Zaloguj się</button></div>
          </div>
        </main>
      </div>
    )
  }

  return (
    <div className="page-wrap">
      <header className="topbar">
        <div className="breadcrumbs">
          <Logo onHome={onHome} compact />
          <ChevronRight size={14} />
          <strong>Historia</strong>
        </div>
      </header>
      <main className="subpage">
        <div className="page-intro"><div><span className="eyebrow">WORKSPACE</span><h1>Historia promptów</h1><p>Wróć do swoich poprzednich sesji.</p></div></div>
        {error && <div className="error-banner" role="alert">{error}</div>}
        {loading && <p className="loading-inline">Ładowanie…</p>}
        {!loading && items.length === 0 && <div className="empty-state">Brak zapisanych sesji.</div>}
        <div className="library">
          {items.map((item, i) => {
            const isConfirming = confirmDeleteId === item.id
            const isDeleting = deletingId === item.id
            return (
              <div className="library-row" key={item.id}>
                <div className="row-number">{String(i + 1).padStart(2, '0')}</div>
                <div className="row-content">
                  <div><strong>{item.title}</strong>{item.category && <span className="category">{item.category}</span>}</div>
                  <p>{new Date(item.created_at).toLocaleString('pl-PL')} — {item.original_prompt}</p>
                </div>
                <div className="library-row-actions">
                  {isConfirming ? (
                    <>
                      <button
                        type="button"
                        className="danger-ghost-button"
                        disabled={isDeleting}
                        onClick={() => void handleDeleteSession(item.id)}
                      >
                        <Trash2 size={13} /> {isDeleting ? 'Usuwanie…' : 'Potwierdź usunięcie'}
                      </button>
                      <button
                        type="button"
                        className="secondary-button"
                        disabled={isDeleting}
                        onClick={() => setConfirmDeleteId(null)}
                      >
                        Anuluj
                      </button>
                    </>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() => void openSession(item.id)}
                        disabled={openingId !== null || deletingId !== null}
                      >
                        {openingId === item.id ? 'Otwieranie…' : 'Otwórz'}
                      </button>
                      <button
                        type="button"
                        className="icon-button"
                        aria-label={`Usuń sesję ${item.title}`}
                        disabled={deletingId !== null}
                        onClick={() => setConfirmDeleteId(item.id)}
                      >
                        <Trash2 size={16} />
                      </button>
                    </>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </main>
    </div>
  )
}

function getVariantSubtitle(label: string, hasDashboardSeed: boolean): string {
  if (!hasDashboardSeed) return `Wersja ${label}`
  if (label === 'V1') return 'Wariant: Krótki'
  if (label === 'V2') return 'Wariant: Rozbudowany'
  if (label === 'V3') return 'Wariant: Krok po kroku'
  return `Wersja ${label}`
}

function ExperimentsPage({
  user,
  onNeedAuth,
  onHome,
  onNotify,
  seed,
}: {
  user: User | null
  onNeedAuth: () => void
  onHome: () => void
  onNotify: (type: ToastType, message: string) => void
  seed?: ExperimentSeed
}) {
  const [items, setItems] = useState<Experiment[]>([])
  const [title, setTitle] = useState(seed?.title || 'Porównanie V1/V2/V3')
  const [v1, setV1] = useState(seed?.v1 || '')
  const [v2, setV2] = useState(seed?.v2 || '')
  const [v3, setV3] = useState(seed?.v3 || '')
  const [active, setActive] = useState<Experiment | null>(null)
  const [savedSnapshot, setSavedSnapshot] = useState<{ title: string; v1: string; v2: string; v3: string } | null>(null)
  const [rows, setRows] = useState<ExperimentScoreRow[] | null>(null)
  const [summary, setSummary] = useState<EvaluationSummary | null>(null)
  const [disclaimer, setDisclaimer] = useState('')
  const [expandedFeedbackRows, setExpandedFeedbackRows] = useState<Set<string>>(new Set())
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState('')
  const formSectionRef = useRef<HTMLElement | null>(null)

  const load = () => {
    if (!user) return
    api.listExperiments()
      .then(setItems)
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) {
          setError('')
          onNeedAuth()
          return
        }
        setError(errMsg(e))
      })
  }
  useEffect(load, [user])

  if (!user) {
    return (
      <div className="page-wrap">
        <header className="topbar">
          <div className="breadcrumbs">
            <Logo onHome={onHome} compact />
            <ChevronRight size={14} />
            <strong>Testy promptów</strong>
          </div>
        </header>
        <main className="subpage"><div className="empty-state">Eksperymenty wymagają konta.<div style={{ marginTop: 14 }}><button type="button" className="primary-button" onClick={onNeedAuth}>Zaloguj się</button></div></div></main>
      </div>
    )
  }

  const hasUnsavedChanges = Boolean(
    active &&
    savedSnapshot &&
    (savedSnapshot.title !== title || savedSnapshot.v1 !== v1 || savedSnapshot.v2 !== v2 || savedSnapshot.v3 !== v3),
  )

  const hasUnsavedVersionChanges = Boolean(
    active &&
    savedSnapshot &&
    (savedSnapshot.v1 !== v1 || savedSnapshot.v2 !== v2 || savedSnapshot.v3 !== v3),
  )

  const handleVersionChange = (setter: (value: string) => void, nextValue: string) => {
    setter(nextValue)
    if (rows !== null || summary !== null) {
      setRows(null)
      setSummary(null)
      setExpandedFeedbackRows(new Set())
    }
  }

  const toggleFeedbackRow = (criterion: string) => {
    setExpandedFeedbackRows((prev) => {
      const next = new Set(prev)
      if (next.has(criterion)) {
        next.delete(criterion)
      } else {
        next.add(criterion)
      }
      return next
    })
  }

  const validateExperimentFields = () => {
    const cleanedTitle = title.trim()
    if (!cleanedTitle) {
      setError('Podaj tytuł eksperymentu przed zapisem.')
      return null
    }
    const versions = [
      { label: 'V1' as const, content: v1 },
      { label: 'V2' as const, content: v2 },
      { label: 'V3' as const, content: v3 },
    ].filter((v) => v.content.trim())
    if (versions.length === 0) {
      setError('Wpisz treść co najmniej jednego wariantu (V1, V2 lub V3) przed zapisem.')
      return null
    }
    return { cleanedTitle, versions }
  }

  const saveExperiment = async (saveAsNew = false) => {
    const validated = validateExperimentFields()
    if (!validated) return

    const isUpdatingExisting = Boolean(active && !saveAsNew)
    setLoading(isUpdatingExisting ? 'update' : 'create')
    setError('')
    try {
      const defaultCriteria = ['Jasność celu', 'Kontekst', 'Precyzja instrukcji', 'Format odpowiedzi', 'Kompletność']
      const exp = isUpdatingExisting && active
        ? await api.updateExperiment(active.id, {
            title: validated.cleanedTitle,
            criteria: active.criteria.length > 0 ? active.criteria : defaultCriteria,
            versions: validated.versions,
          })
        : await api.createExperiment({
            title: validated.cleanedTitle,
            criteria: defaultCriteria,
            versions: validated.versions,
          })

      setActive(exp)
      setTitle(exp.title)
      setSavedSnapshot({ title: exp.title, v1, v2, v3 })
      setRows(null)
      setSummary(null)
      setDisclaimer('')
      setExpandedFeedbackRows(new Set())
      onNotify(
        'success',
        isUpdatingExisting
          ? 'Zapisano zmiany w eksperymencie.'
          : 'Utworzono nowy eksperyment.',
      )
      load()
    } catch (e) {
      const msg = errMsg(e)
      setError(msg)
      if (msg === GEMINI_UNAVAILABLE_MESSAGE) {
        onNotify('error', GEMINI_UNAVAILABLE_MESSAGE)
      }
    } finally {
      setLoading('')
    }
  }

  const runEval = async () => {
    if (!active || hasUnsavedChanges || loading) return
    setLoading('eval')
    setError('')
    setRows(null)
    setSummary(null)
    setExpandedFeedbackRows(new Set())
    try {
      const result = await api.evaluateExperiment(active.id)
      setRows(result.rows)
      setSummary(result.summary)
      setDisclaimer(result.disclaimer)
      onNotify('success', 'Zakończono ocenę wariantów.')
      load()
    } catch (e) {
      setRows(null)
      setSummary(null)
      const msg = errMsg(e)
      setError(msg)
      if (msg === GEMINI_UNAVAILABLE_MESSAGE) {
        onNotify('error', GEMINI_UNAVAILABLE_MESSAGE)
      }
    } finally {
      setLoading('')
    }
  }

  const handleDeleteExperiment = async (id: number) => {
    if (deletingId !== null) return
    setDeletingId(id)
    setError('')
    try {
      await api.deleteExperiment(id)
      setConfirmDeleteId(null)
      if (active?.id === id) {
        setActive(null)
        setSavedSnapshot(null)
        setRows(null)
        setSummary(null)
        setDisclaimer('')
        setExpandedFeedbackRows(new Set())
      }
      onNotify('success', 'Eksperyment został usunięty.')
      load()
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        onNeedAuth()
        return
      }
      const msg = `Nie udało się usunąć eksperymentu: ${errMsg(e)}`
      setError(msg)
      onNotify('error', msg)
    } finally {
      setDeletingId(null)
    }
  }

  const renderSummaryOutcomeBanner = (evalSummary: EvaluationSummary) => {
    if (evalSummary.outcome === 'winner') {
      return (
        <div className="success-banner eval-outcome-banner" role="status">
          <Trophy size={18} style={{ flex: 'none', marginTop: 1 }} />
          <div>
            <strong>{evalSummary.message}</strong>
            {evalSummary.comparability_note && (
              <div className="eval-outcome-subnote">{evalSummary.comparability_note}</div>
            )}
          </div>
        </div>
      )
    }

    if (evalSummary.outcome === 'tie') {
      return (
        <div className="info-banner eval-outcome-banner eval-tie-banner" role="status">
          <Scale size={18} style={{ flex: 'none', marginTop: 1 }} />
          <div>
            <strong>{evalSummary.message}</strong>
            <div className="eval-outcome-subnote">
              Wszystkie powyższe warianty osiągnęły identyczną najwyższą średnią — brak arbitralnego rozstrzygnięcia.
              {evalSummary.comparability_note ? ` ${evalSummary.comparability_note}` : ''}
            </div>
          </div>
        </div>
      )
    }

    if (evalSummary.outcome === 'incomparable') {
      return (
        <div className="warning-banner eval-outcome-banner" role="status">
          <AlertTriangle size={18} style={{ flex: 'none', marginTop: 1 }} />
          <div>
            <strong>{evalSummary.message}</strong>
            {evalSummary.comparability_note && (
              <div className="eval-outcome-subnote">{evalSummary.comparability_note}</div>
            )}
          </div>
        </div>
      )
    }

    if (evalSummary.outcome === 'insufficient_variants') {
      return (
        <div className="warning-banner eval-outcome-banner" role="status">
          <Info size={18} style={{ flex: 'none', marginTop: 1 }} />
          <div>
            <strong>{evalSummary.message}</strong>
            {evalSummary.comparability_note && (
              <div className="eval-outcome-subnote">{evalSummary.comparability_note}</div>
            )}
          </div>
        </div>
      )
    }

    return (
      <div className="warning-banner eval-outcome-banner" role="status">
        <AlertCircle size={18} style={{ flex: 'none', marginTop: 1 }} />
        <div>
          <strong>{evalSummary.message}</strong>
        </div>
      </div>
    )
  }

  return (
    <div className="page-wrap">
      <header className="topbar">
        <div className="breadcrumbs">
          <Logo onHome={onHome} compact />
          <ChevronRight size={14} />
          <strong>Testy promptów</strong>
        </div>
      </header>
      <main className="subpage">
        <div className="page-intro"><div><span className="eyebrow">WORKSPACE</span><h1>Testy promptów</h1><p>Porównuj warianty według tych samych kryteriów. Wyniki to szacunki modelu.</p></div></div>
        {error && (
          <div className="error-banner" role="alert">
            <AlertCircle size={16} style={{ flex: 'none', marginTop: 1 }} />
            <div style={{ flex: 1 }}>
              <span>{error}</span>
              {active && !hasUnsavedChanges && loading !== 'eval' && (
                <div style={{ marginTop: 8 }}>
                  <button type="button" className="secondary-button" onClick={runEval}>
                    <RefreshCw size={13} /> Ponów ewaluację
                  </button>
                </div>
              )}
            </div>
          </div>
        )}
        {seed && <div className="info-banner" role="status">Wszystkie trzy warianty wczytano do pól V1–V3. Aktywny prompt znajduje się w polu {seed.activeSlot}.</div>}
        <section ref={formSectionRef} className="editor-card experiment-form-card" aria-label="Formularz testów promptów">
          <div className="section-head compact">
            <div>
              <span className="eyebrow">01 / WERSJE DO PORÓWNANIA</span>
              <h2>{active ? `Edycja eksperymentu: ${active.title}` : 'Przygotuj warianty promptu'}</h2>
            </div>
            {active && (
              <button
                type="button"
                className="secondary-button"
                disabled={Boolean(loading)}
                onClick={() => {
                  setActive(null)
                  setSavedSnapshot(null)
                  setTitle('Porównanie V1/V2/V3')
                  setV1('')
                  setV2('')
                  setV3('')
                  setRows(null)
                  setSummary(null)
                  setDisclaimer('')
                  setExpandedFeedbackRows(new Set())
                  setError('')
                }}
              >
                <Plus size={14} /> Nowy eksperyment
              </button>
            )}
          </div>
          <div className="experiment-form">
            <label className="experiment-field">
              <span className="experiment-field-title">Tytuł eksperymentu</span>
              <input
                className="form-control"
                value={title}
                onChange={(e) => {
                  setTitle(e.target.value)
                  if (error) setError('')
                }}
              />
              <span className="experiment-field-help">Nazwa porównania V1 / V2 / V3</span>
            </label>
            <div className="experiment-version-grid">
              {([['V1', v1, setV1], ['V2', v2, setV2], ['V3', v3, setV3]] as const).map(([label, val, setVal]) => (
                <label className="experiment-field" key={label}>
                  <span className="experiment-version-label">
                    <strong>{label}</strong>
                    <small>{getVariantSubtitle(label, Boolean(seed))}</small>
                  </span>
                  <textarea
                    className="form-control experiment-textarea"
                    value={val}
                    onChange={(e) => {
                      handleVersionChange(setVal, e.target.value)
                      if (error) setError('')
                    }}
                    aria-label={`${label} — treść promptu`}
                  />
                </label>
              ))}
            </div>
          </div>
          {hasUnsavedChanges && (
            <div className="warning-banner" role="status" style={{ margin: 0 }}>
              <Info size={16} style={{ flex: 'none', marginTop: 1 }} />
              <span>
                {hasUnsavedVersionChanges
                  ? 'Treść wariantów została zmieniona — poprzednie podsumowanie wyczyszczono. Zapisz zmiany, a następnie uruchom nową ocenę.'
                  : 'Tytuł eksperymentu został zmieniony. Zapisz zmiany przed uruchomieniem oceny.'}
              </span>
            </div>
          )}
          <div className="experiment-actions">
            <div>
              <strong>Akcje</strong>
              <span>{active ? 'Zaktualizuj bieżący eksperyment lub zapisz jako kopię' : 'Zapisz i uruchom ocenę przez Gemini'}</span>
            </div>
            <div className="experiment-action-buttons">
              {active ? (
                <>
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={() => void saveExperiment(false)}
                    disabled={Boolean(loading)}
                  >
                    {loading === 'update' ? 'Zapisywanie zmian…' : 'Zapisz zmiany'}
                  </button>
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={() => void saveExperiment(true)}
                    disabled={Boolean(loading)}
                  >
                    {loading === 'create' ? 'Tworzenie kopii…' : 'Zapisz jako nowy'}
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => void saveExperiment(false)}
                  disabled={Boolean(loading)}
                >
                  {loading === 'create' ? 'Zapisywanie…' : 'Zapisz'}
                </button>
              )}
              <button
                type="button"
                className="primary-button"
                onClick={runEval}
                disabled={!active || hasUnsavedChanges || Boolean(loading)}
              >
                {loading === 'eval' ? 'Oceniam…' : rows ? 'Oceń ponownie' : 'Uruchom ocenę'}
              </button>
            </div>
          </div>

          {loading === 'eval' && (
            <div className="info-banner" role="status" style={{ margin: 0 }}>
              <RefreshCw size={16} style={{ flex: 'none', marginTop: 1 }} />
              <span>Trwa ewaluacja wariantów przez model Gemini… Poprzednie podsumowanie zostało wyczyszczone do czasu zakończenia obliczeń.</span>
            </div>
          )}

          {rows && summary && (
            <div className="test-box">
              <div className="test-tabs">
                <button type="button" className="selected">Podsumowanie i porównanie wersji</button>
              </div>

              <section className="eval-summary" aria-label="Podsumowanie ewaluacji wariantów">
                <div className="eval-summary-head">
                  <div>
                    <span className="eyebrow">02 / PODSUMOWANIE WYNIKÓW</span>
                    <h3>Średnia ocena i porównanie wariantów</h3>
                  </div>
                  <span className="eval-scale-tag">
                    Skala {summary.scale_min}–{summary.scale_max} · wyższa ocena = lepszy wynik
                  </span>
                </div>

                {renderSummaryOutcomeBanner(summary)}

                <div className="eval-summary-grid">
                  {summary.variants.map((variant) => {
                    const isTieBest = variant.is_best && summary.outcome === 'tie'
                    const isSingleBest = variant.is_best && summary.outcome === 'winner'
                    const cardClass = [
                      'eval-variant-card',
                      isSingleBest ? 'is-best' : '',
                      isTieBest ? 'is-tie' : '',
                      variant.has_data && !variant.is_complete ? 'is-partial' : '',
                      !variant.has_data ? 'is-empty' : '',
                    ].filter(Boolean).join(' ')

                    return (
                      <article key={variant.variant_label} className={cardClass}>
                        <div className="eval-variant-top">
                          <div>
                            <strong className="eval-variant-name">{variant.variant_label}</strong>
                            <span className="eval-variant-subtitle">
                              {getVariantSubtitle(variant.variant_label, Boolean(seed))}
                            </span>
                          </div>
                          {isSingleBest && (
                            <span className="eval-badge eval-badge-best">
                              <Trophy size={12} /> Najlepszy wariant
                            </span>
                          )}
                          {isTieBest && (
                            <span className="eval-badge eval-badge-tie">
                              <Award size={12} /> Najlepszy wariant (remis)
                            </span>
                          )}
                          {!variant.has_data && (
                            <span className="eval-badge eval-badge-empty">Brak ocen</span>
                          )}
                          {variant.has_data && !variant.is_best && !variant.is_complete && (
                            <span className="eval-badge eval-badge-partial">Ewaluacja częściowa</span>
                          )}
                          {variant.has_data && !variant.is_best && variant.is_complete && (
                            <span className="eval-badge eval-badge-complete">Kompletna</span>
                          )}
                        </div>

                        <div className="eval-variant-score-block">
                          {variant.has_data && variant.average_score !== null ? (
                            <>
                              <div className="eval-variant-average">
                                <strong>{variant.average_score.toFixed(2)}</strong>
                                <span>/ {summary.scale_max}</span>
                              </div>
                              <div className="eval-variant-meta">
                                Uwzględnione oceny: <strong>{variant.available_count} / {variant.total_criteria_count}</strong> kryteriów
                              </div>
                              <div className="eval-variant-completeness">
                                {variant.is_complete
                                  ? 'Kompletność: pełna ewaluacja wszystkich kryteriów.'
                                  : `Ewaluacja nie jest kompletna (brak ocen dla: ${variant.missing_criteria.join(', ')}).`}
                              </div>
                            </>
                          ) : (
                            <>
                              <div className="eval-variant-no-data">
                                Brak wystarczających danych do obliczenia średniej
                              </div>
                              <div className="eval-variant-meta">
                                Uwzględnione oceny: <strong>0 / {variant.total_criteria_count}</strong> kryteriów
                              </div>
                            </>
                          )}
                        </div>
                      </article>
                    )
                  })}
                </div>

                {summary.warnings.length > 0 && (
                  <div className="eval-warnings" role="note">
                    <strong>Uwagi walidacji danych ({summary.warnings.length}):</strong>
                    <ul>
                      {summary.warnings.map((w, idx) => (
                        <li key={`${idx}-${w}`}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </section>

              <div className="info-banner" style={{ margin: '0 22px 12px' }}>{disclaimer}</div>
              <div className="test-table">
                <div className="test-header"><span>KRYTERIUM</span><b>V1</b><b>V2</b><b>V3</b></div>
                {rows.map((r) => {
                  const validVals = CANONICAL_VERSION_LABELS
                    .map((k) => r.scores[k])
                    .filter(isValidScore)
                  const best = validVals.length > 0 ? Math.max(...validVals) : null
                  const feedbackEntries = CANONICAL_VERSION_LABELS
                    .map((k) => [k, r.feedback?.[k]?.trim() || ''] as const)
                    .filter(([, text]) => Boolean(text))
                  const isFeedbackOpen = expandedFeedbackRows.has(r.criterion)

                  return (
                    <div key={r.criterion}>
                      <div className="test-row">
                        <div className="test-criterion-cell">
                          <span>{r.criterion}</span>
                          {feedbackEntries.length > 0 && (
                            <button
                              type="button"
                              className="test-feedback-toggle"
                              aria-expanded={isFeedbackOpen}
                              onClick={() => toggleFeedbackRow(r.criterion)}
                            >
                              {isFeedbackOpen ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                              {isFeedbackOpen ? 'Ukryj uzasadnienie' : 'Uzasadnienie oceny'}
                            </button>
                          )}
                        </div>
                        {CANONICAL_VERSION_LABELS.map((k) => {
                          const score = r.scores[k]
                          const hasScore = isValidScore(score)
                          const isRowBest = hasScore && best !== null && score === best
                          return (
                            <span
                              key={k}
                              className={isRowBest ? 'best' : !hasScore ? 'missing-score' : ''}
                            >
                              {hasScore ? score : '—'}
                            </span>
                          )
                        })}
                      </div>
                      {isFeedbackOpen && feedbackEntries.length > 0 && (
                        <div className="test-feedback-panel">
                          <ul className="test-feedback-list">
                            {feedbackEntries.map(([variantLabel, text]) => (
                              <li key={variantLabel} className="test-feedback-item">
                                <span className="test-feedback-badge">{variantLabel}</span>
                                <span>{text}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            </div>
          )}
        </section>

        <div className="library" style={{ marginTop: 18 }}>
          {items.map((item) => {
            const isConfirming = confirmDeleteId === item.id
            const isDeleting = deletingId === item.id
            return (
              <div className="library-row" key={item.id}>
                <div className="row-content">
                  <div><strong>{item.title}</strong></div>
                  <p>{new Date(item.created_at).toLocaleString('pl-PL')} · {item.versions.length} wersje</p>
                </div>
                <div className="library-row-actions">
                  {isConfirming ? (
                    <>
                      <button
                        type="button"
                        className="danger-ghost-button"
                        disabled={isDeleting}
                        onClick={() => void handleDeleteExperiment(item.id)}
                      >
                        <Trash2 size={13} /> {isDeleting ? 'Usuwanie…' : 'Potwierdź usunięcie'}
                      </button>
                      <button
                        type="button"
                        className="secondary-button"
                        disabled={isDeleting}
                        onClick={() => setConfirmDeleteId(null)}
                      >
                        Anuluj
                      </button>
                    </>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="secondary-button"
                        disabled={deletingId !== null}
                        onClick={() => {
                          const nextV1 = item.versions.find((v) => v.label === 'V1')?.content || ''
                          const nextV2 = item.versions.find((v) => v.label === 'V2')?.content || ''
                          const nextV3 = item.versions.find((v) => v.label === 'V3')?.content || ''
                          const resolvedEval = resolveStoredExperimentEvaluation(
                            item.evaluation_json,
                            item.criteria,
                            item.versions.map((v) => v.label),
                          )
                          setActive(item)
                          setTitle(item.title)
                          setV1(nextV1)
                          setV2(nextV2)
                          setV3(nextV3)
                          setSavedSnapshot({ title: item.title, v1: nextV1, v2: nextV2, v3: nextV3 })
                          setError('')
                          setRows(resolvedEval ? resolvedEval.rows : null)
                          setSummary(resolvedEval ? resolvedEval.summary : null)
                          setDisclaimer(resolvedEval ? resolvedEval.disclaimer : '')
                          setExpandedFeedbackRows(new Set())
                          formSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
                        }}
                      >
                        Otwórz
                      </button>
                      <button
                        type="button"
                        className="icon-button"
                        disabled={deletingId !== null}
                        onClick={() => setConfirmDeleteId(item.id)}
                        aria-label={`Usuń eksperyment ${item.title}`}
                      >
                        <Trash2 size={16} />
                      </button>
                    </>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </main>
    </div>
  )
}

function SettingsPage({
  user,
  onLogout,
  onLogin,
  onHome,
  onUserUpdated,
  onRefreshUser,
  onAccountDeleted,
  onNotify,
}: {
  user: User | null
  onLogout: () => void
  onLogin: () => void
  onHome: () => void
  onUserUpdated: (updated: User) => void
  onRefreshUser: () => Promise<User | null>
  onAccountDeleted: (message: string) => void
  onNotify: (type: ToastType, message: string) => void
}) {
  const [passwordOpen, setPasswordOpen] = useState(false)
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showCurrent, setShowCurrent] = useState(false)
  const [showNew, setShowNew] = useState(false)
  const [showConfirm, setShowConfirm] = useState(false)
  const [pwdStatus, setPwdStatus] = useState<OpStatus>('idle')
  const [pwdMessage, setPwdMessage] = useState('')

  const [verifyStatus, setVerifyStatus] = useState<OpStatus>('idle')
  const [verifyMessage, setVerifyMessage] = useState('')
  const [cooldownLeft, setCooldownLeft] = useState(0)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [deleteCurrentPassword, setDeleteCurrentPassword] = useState('')
  const [deleteConfirmed, setDeleteConfirmed] = useState(false)
  const [deleteStatus, setDeleteStatus] = useState<OpStatus>('idle')
  const [deleteMessage, setDeleteMessage] = useState('')

  useEffect(() => {
    if (!user) return
    void onRefreshUser().catch(() => {
      /* handled by parent session check */
    })
  }, [])

  useEffect(() => {
    if (cooldownLeft <= 0) return
    const timer = window.setInterval(() => {
      setCooldownLeft((prev) => (prev > 1 ? prev - 1 : 0))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [cooldownLeft])

  const rules = evaluatePasswordRules(newPassword, confirmPassword, currentPassword, user?.email)
  const isPasswordFormValid =
    currentPassword.length > 0 &&
    rules.minLength &&
    rules.maxBytes &&
    rules.hasLower &&
    rules.hasUpper &&
    rules.hasDigitOrSymbol &&
    rules.notSameAsCurrent &&
    rules.notSameAsEmail &&
    rules.matchesConfirm

  const submitPasswordChange = async (e?: FormEvent) => {
    e?.preventDefault()
    if (!user) return

    if (!currentPassword) {
      setPwdStatus('validation_error')
      setPwdMessage('Wpisz aktualne hasło.')
      return
    }
    if (!isPasswordFormValid) {
      setPwdStatus('validation_error')
      setPwdMessage('Nowe hasło nie spełnia wszystkich wymagań bezpieczeństwa lub potwierdzenie nie jest zgodne.')
      return
    }

    setPwdStatus('submitting')
    setPwdMessage('')
    try {
      const res = await api.changePassword({
        current_password: currentPassword,
        new_password: newPassword,
        confirm_password: confirmPassword,
      })
      onUserUpdated(res.user)
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setShowCurrent(false)
      setShowNew(false)
      setShowConfirm(false)
      setPwdStatus('success')
      setPwdMessage(res.message)
      onNotify('success', res.message)
    } catch (err) {
      const classified = classifyApiError(err)
      setPwdStatus(classified.status)
      setPwdMessage(classified.message)
    }
  }

  const triggerResendVerification = async () => {
    if (!user || verifyStatus === 'submitting' || cooldownLeft > 0) return
    setVerifyStatus('submitting')
    setVerifyMessage('')
    try {
      const res = await api.resendVerification()
      setVerifyStatus('success')
      setVerifyMessage(res.message)
      onNotify('success', res.message)
      if (res.cooldown_seconds > 0) {
        setCooldownLeft(res.cooldown_seconds)
      }
      if (res.already_verified) {
        await onRefreshUser()
      }
    } catch (err) {
      const classified = classifyApiError(err)
      setVerifyStatus(classified.status)
      setVerifyMessage(classified.message)
    }
  }

  const submitAccountDeletion = async (e?: FormEvent) => {
    e?.preventDefault()
    if (!user || deleteStatus === 'submitting') return
    if (!deleteCurrentPassword) {
      setDeleteStatus('validation_error')
      setDeleteMessage('Wpisz aktualne hasło, aby potwierdzić usunięcie konta.')
      return
    }
    if (!deleteConfirmed) {
      setDeleteStatus('validation_error')
      setDeleteMessage('Zaznacz potwierdzenie, aby kontynuować.')
      return
    }

    setDeleteStatus('submitting')
    setDeleteMessage('')
    try {
      const result = await api.deleteAccount({ current_password: deleteCurrentPassword })
      onNotify('success', result.message)
      onAccountDeleted(result.message)
    } catch (err) {
      const classified = classifyApiError(err)
      setDeleteStatus(classified.status)
      setDeleteMessage(classified.message)
    }
  }

  return (
    <div className="page-wrap">
      <header className="topbar">
        <div className="breadcrumbs">
          <Logo onHome={onHome} compact />
          <ChevronRight size={14} />
          <strong>Ustawienia</strong>
        </div>
      </header>
      <main className="subpage">
        <div className="page-intro">
          <div>
            <span className="eyebrow">WORKSPACE</span>
            <h1>Ustawienia</h1>
            <p>Konto, status bezpieczeństwa i podstawowe informacje o prywatności.</p>
          </div>
        </div>

        <div className="settings-list">
          <div className="setting-row">
            <div>
              <strong>Konto</strong>
              <span>
                {user
                  ? `${user.display_name} · ${user.email} · Utworzono ${new Date(user.created_at).toLocaleDateString('pl-PL')}`
                  : 'Jesteś w trybie gościa. Zaloguj się, aby zarządzać bezpieczeństwem konta.'}
              </span>
            </div>
            {user
              ? <button type="button" className="secondary-button" onClick={onLogout}>Wyloguj</button>
              : <button type="button" className="primary-button" onClick={onLogin}>Zaloguj / Zarejestruj</button>}
          </div>
          <div className="setting-row">
            <div>
              <strong>Język interfejsu</strong>
              <span>Aplikacja PromptLab jest obecnie dostępna wyłącznie w języku polskim.</span>
            </div>
            <span className="settings-lang-badge">Polski (PL)</span>
          </div>
          <div className="setting-row">
            <div>
              <strong>Prywatność</strong>
              <span>
                Prompty są wysyłane do backendu i (przy włączonym Gemini) do Google AI.
                Nie dodawaj haseł ani wrażliwych danych osobowych do treści promptów.
              </span>
            </div>
          </div>
        </div>

        {user && (
          <section className="security-section" aria-label="Bezpieczeństwo konta">
            <div className="security-section-head">
              <span className="eyebrow">OCHRONA KONTA</span>
              <h2>Bezpieczeństwo konta</h2>
            </div>

            {!user.email_verified && (
              <div className="warning-banner" role="status">
                <ShieldAlert size={18} style={{ flex: 'none', marginTop: 1 }} />
                <div>
                  <strong>Wymagane działanie: potwierdź swój adres e-mail</strong>
                  <div>
                    Adres <strong>{user.email}</strong> nie został jeszcze potwierdzony.
                    Sprawdź skrzynkę odbiorczą i otwórz jednorazowy link weryfikacyjny lub wyślij nową wiadomość poniżej.
                  </div>
                </div>
              </div>
            )}

            <div className="settings-list">
              <div className="setting-row">
                <div>
                  <strong>
                    Status adresu e-mail
                    {user.email_verified ? (
                      <span className="badge-verified"><CheckCircle2 size={12} /> Potwierdzony</span>
                    ) : (
                      <span className="badge-unverified"><AlertCircle size={12} /> Niepotwierdzony</span>
                    )}
                  </strong>
                  <span>
                    {user.email_verified
                      ? user.email_verified_at
                        ? `Adres ${user.email} został potwierdzony ${new Date(user.email_verified_at).toLocaleString('pl-PL')}.`
                        : `Adres ${user.email} jest potwierdzony.`
                      : `Adres ${user.email} oczekuje na potwierdzenie. Link weryfikacyjny jest jednorazowy i ważny 24 godziny.`}
                  </span>
                </div>
                {!user.email_verified && (
                  <div className="security-actions-group">
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={triggerResendVerification}
                      disabled={verifyStatus === 'submitting' || cooldownLeft > 0}
                    >
                      <Mail size={14} />
                      {verifyStatus === 'submitting'
                        ? 'Wysyłanie…'
                        : cooldownLeft > 0
                          ? `Odczekaj ${cooldownLeft} s`
                          : 'Wyślij link ponownie'}
                    </button>
                    <a className="secondary-button" href="/verify-email" style={{ textDecoration: 'none' }}>
                      Wpisz kod weryfikacyjny
                    </a>
                  </div>
                )}
              </div>

              {verifyMessage && (
                <div style={{ padding: '0 25px' }}>
                  <div className={verifyStatus === 'success' ? 'success-banner' : 'error-banner'} role="status">
                    {verifyStatus === 'success' ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />}
                    <div style={{ flex: 1 }}>
                      <span>{verifyMessage}</span>
                      {(verifyStatus === 'network_error' || verifyStatus === 'server_error') && (
                        <div style={{ marginTop: 8 }}>
                          <button type="button" className="secondary-button" onClick={triggerResendVerification}>
                            <RefreshCw size={13} /> Spróbuj ponownie
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              )}

              <div className="setting-row">
                <div>
                  <strong>Hasło i aktywne sesje</strong>
                  <span>
                    {user.password_changed_at
                      ? `Ostatnia zmiana hasła: ${new Date(user.password_changed_at).toLocaleString('pl-PL')}. Zmiana hasła wylogowuje pozostałe sesje.`
                      : 'Hasło nie było zmieniane od utworzenia konta. Zmiana hasła automatycznie wyloguje wszystkie inne aktywne sesje.'}
                  </span>
                </div>
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    setPasswordOpen((prev) => !prev)
                    setPwdStatus('idle')
                    setPwdMessage('')
                  }}
                >
                  <KeyRound size={14} /> {passwordOpen ? 'Zamknij formularz' : 'Zmień hasło'}
                </button>
              </div>

              {passwordOpen && (
                <form className="password-panel" onSubmit={submitPasswordChange} noValidate>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--navy)', fontWeight: 600, fontSize: 13 }}>
                    <ShieldCheck size={16} color="var(--blue)" />
                    <span>Zmiana hasła do konta</span>
                  </div>

                  <div className="password-form-grid">
                    <label>
                      Aktualne hasło
                      <div className="password-field-wrap">
                        <input
                          type={showCurrent ? 'text' : 'password'}
                          value={currentPassword}
                          onChange={(e) => {
                            setCurrentPassword(e.target.value)
                            if (pwdStatus !== 'idle' && pwdStatus !== 'submitting') setPwdStatus('idle')
                          }}
                          disabled={pwdStatus === 'submitting'}
                          autoComplete="current-password"
                          required
                        />
                        <button
                          type="button"
                          className="password-toggle-btn"
                          onClick={() => setShowCurrent((v) => !v)}
                          aria-label={showCurrent ? 'Ukryj aktualne hasło' : 'Pokaż aktualne hasło'}
                        >
                          {showCurrent ? <EyeOff size={15} /> : <Eye size={15} />}
                        </button>
                      </div>
                    </label>

                    <label>
                      Nowe hasło
                      <div className="password-field-wrap">
                        <input
                          type={showNew ? 'text' : 'password'}
                          value={newPassword}
                          onChange={(e) => {
                            setNewPassword(e.target.value)
                            if (pwdStatus !== 'idle' && pwdStatus !== 'submitting') setPwdStatus('idle')
                          }}
                          disabled={pwdStatus === 'submitting'}
                          autoComplete="new-password"
                          maxLength={128}
                          required
                        />
                        <button
                          type="button"
                          className="password-toggle-btn"
                          onClick={() => setShowNew((v) => !v)}
                          aria-label={showNew ? 'Ukryj nowe hasło' : 'Pokaż nowe hasło'}
                        >
                          {showNew ? <EyeOff size={15} /> : <Eye size={15} />}
                        </button>
                      </div>
                    </label>

                    <label>
                      Potwierdź nowe hasło
                      <div className="password-field-wrap">
                        <input
                          type={showConfirm ? 'text' : 'password'}
                          value={confirmPassword}
                          onChange={(e) => {
                            setConfirmPassword(e.target.value)
                            if (pwdStatus !== 'idle' && pwdStatus !== 'submitting') setPwdStatus('idle')
                          }}
                          disabled={pwdStatus === 'submitting'}
                          autoComplete="new-password"
                          maxLength={128}
                          required
                        />
                        <button
                          type="button"
                          className="password-toggle-btn"
                          onClick={() => setShowConfirm((v) => !v)}
                          aria-label={showConfirm ? 'Ukryj potwierdzenie hasła' : 'Pokaż potwierdzenie hasła'}
                        >
                          {showConfirm ? <EyeOff size={15} /> : <Eye size={15} />}
                        </button>
                      </div>
                    </label>
                  </div>

                  <div className="password-rules" aria-label="Wymagania dotyczące hasła">
                    <span className={`password-rule ${rules.minLength && rules.maxBytes ? 'ok' : 'pending'}`}>
                      {rules.minLength && rules.maxBytes ? <Check size={13} /> : <Info size={13} />} 8 znaków (maks. 72 bajty)
                    </span>
                    <span className={`password-rule ${rules.hasLower ? 'ok' : 'pending'}`}>
                      {rules.hasLower ? <Check size={13} /> : <Info size={13} />} Mała litera
                    </span>
                    <span className={`password-rule ${rules.hasUpper ? 'ok' : 'pending'}`}>
                      {rules.hasUpper ? <Check size={13} /> : <Info size={13} />} Wielka litera
                    </span>
                    <span className={`password-rule ${rules.hasDigitOrSymbol ? 'ok' : 'pending'}`}>
                      {rules.hasDigitOrSymbol ? <Check size={13} /> : <Info size={13} />} Cyfra lub znak specjalny
                    </span>
                    <span className={`password-rule ${rules.notSameAsCurrent && rules.notSameAsEmail ? 'ok' : 'pending'}`}>
                      {rules.notSameAsCurrent && rules.notSameAsEmail ? <Check size={13} /> : <Info size={13} />} Różne od obecnego i e-maila
                    </span>
                    <span className={`password-rule ${rules.matchesConfirm ? 'ok' : 'pending'}`}>
                      {rules.matchesConfirm ? <Check size={13} /> : <Info size={13} />} Zgodne potwierdzenie
                    </span>
                  </div>

                  {pwdMessage && (
                    <div
                      className={pwdStatus === 'success' ? 'success-banner' : 'error-banner'}
                      role="status"
                      style={{ marginTop: 14, marginBottom: 0 }}
                    >
                      {pwdStatus === 'success' ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />}
                      <div style={{ flex: 1 }}>
                        <span>{pwdMessage}</span>
                        {pwdStatus === 'auth_error' && (
                          <div style={{ marginTop: 8 }}>
                            <button type="button" className="secondary-button" onClick={onLogin}>
                              Zaloguj się ponownie
                            </button>
                          </div>
                        )}
                        {(pwdStatus === 'network_error' || pwdStatus === 'server_error') && (
                          <div style={{ marginTop: 8 }}>
                            <button type="button" className="secondary-button" onClick={() => void submitPasswordChange()}>
                              <RefreshCw size={13} /> Spróbuj ponownie
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  )}

                  <div style={{ display: 'flex', gap: 10, marginTop: 16 }}>
                    <button
                      type="submit"
                      className="primary-button"
                      disabled={pwdStatus === 'submitting' || !isPasswordFormValid}
                    >
                      {pwdStatus === 'submitting' ? 'Zapisywanie nowego hasła…' : 'Zapisz nowe hasło'}
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={pwdStatus === 'submitting'}
                      onClick={() => {
                        setCurrentPassword('')
                        setNewPassword('')
                        setConfirmPassword('')
                        setPwdStatus('idle')
                        setPwdMessage('')
                        setPasswordOpen(false)
                      }}
                    >
                      Anuluj
                    </button>
                  </div>
                </form>
              )}
            </div>
          </section>
        )}

        {user && (
          <section className="danger-zone" aria-labelledby="account-deletion-title">
            <div className="danger-zone-head">
              <span className="eyebrow">STREFA NIEBEZPIECZNA</span>
              <h2 id="account-deletion-title">Usunięcie konta</h2>
              <p>
                Usunięcie konta jest trwałe i nie można go cofnąć. Zostaną usunięte Twoje zapisane prompty,
                historia, eksperymenty i pozostałe dane konta.
              </p>
            </div>
            {!deleteOpen ? (
              <div className="danger-zone-body">
                <button
                  type="button"
                  className="danger-button"
                  onClick={() => {
                    setDeleteOpen(true)
                    setDeleteStatus('idle')
                    setDeleteMessage('')
                  }}
                >
                  <Trash2 size={15} /> Usuń konto
                </button>
              </div>
            ) : (
              <form className="danger-zone-body danger-form" onSubmit={submitAccountDeletion}>
                <p id="account-deletion-warning" className="warning-banner" role="note">
                  Ta operacja bezpowrotnie usunie konto i powiązane dane. Aby ją potwierdzić, wpisz aktualne hasło
                  i zaznacz pole poniżej.
                </p>
                <label>
                  Aktualne hasło
                  <input
                    type="password"
                    value={deleteCurrentPassword}
                    onChange={(e) => {
                      setDeleteCurrentPassword(e.target.value)
                      if (deleteStatus !== 'idle' && deleteStatus !== 'submitting') {
                        setDeleteStatus('idle')
                        setDeleteMessage('')
                      }
                    }}
                    autoComplete="current-password"
                    maxLength={128}
                    required
                    disabled={deleteStatus === 'submitting'}
                  />
                </label>
                <label className="danger-confirmation">
                  <input
                    type="checkbox"
                    checked={deleteConfirmed}
                    onChange={(e) => {
                      setDeleteConfirmed(e.target.checked)
                      if (deleteStatus !== 'idle' && deleteStatus !== 'submitting') {
                        setDeleteStatus('idle')
                        setDeleteMessage('')
                      }
                    }}
                    required
                    disabled={deleteStatus === 'submitting'}
                  />
                  <span>Rozumiem, że usunięcie konta jest trwałe i obejmuje wszystkie zapisane dane.</span>
                </label>
                {deleteMessage && (
                  <div className="error-banner" role="alert">
                    <AlertCircle size={16} />
                    <div>
                      <span>{deleteMessage}</span>
                      {deleteStatus === 'auth_error' && (
                        <div style={{ marginTop: 8 }}>
                          <button type="button" className="secondary-button" onClick={onLogin}>
                            Zaloguj się ponownie
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                )}
                <div className="danger-zone-actions">
                  <button
                    type="submit"
                    className="danger-button"
                    disabled={
                      deleteStatus === 'submitting' ||
                      !deleteCurrentPassword ||
                      !deleteConfirmed
                    }
                  >
                    {deleteStatus === 'submitting' ? 'Usuwanie konta…' : 'Usuń trwale konto'}
                  </button>
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={deleteStatus === 'submitting'}
                    onClick={() => {
                      setDeleteOpen(false)
                      setDeleteCurrentPassword('')
                      setDeleteConfirmed(false)
                      setDeleteStatus('idle')
                      setDeleteMessage('')
                    }}
                  >
                    Anuluj
                  </button>
                </div>
              </form>
            )}
          </section>
        )}
      </main>
    </div>
  )
}

export default function Page() {
  const [view, setView] = useState<AppView>('landing')
  const [page, setPage] = useState<AppPage>('dashboard')
  const [authInitialMode, setAuthInitialMode] = useState<AuthMode>('login')
  const [freshKey, setFreshKey] = useState(0)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [user, setUser] = useState<User | null>(null)
  const [seed, setSeed] = useState<{ prompt: string; category: string } | null>(null)
  const [restoredSession, setRestoredSession] = useState<SessionDetail | null>(null)
  const [testSeed, setTestSeed] = useState<ExperimentSeed | null>(null)
  const [bootstrapped, setBootstrapped] = useState(false)
  const [accountDeleteNotice, setAccountDeleteNotice] = useState('')
  const [toasts, setToasts] = useState<ToastMessage[]>([])
  const toastIdCounter = useRef(0)

  const notify = useCallback((type: ToastType, message: string) => {
    const cleaned = message.trim()
    if (!cleaned) return
    setToasts((prev) => {
      if (prev.length > 0 && prev[prev.length - 1].message === cleaned && prev[prev.length - 1].type === type) {
        return prev
      }
      toastIdCounter.current += 1
      return [...prev.slice(-3), { id: toastIdCounter.current, type, message: cleaned }]
    })
  }, [])

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((item) => item.id !== id))
  }, [])

  const navigate = useCallback(
    (nextView: AppView, nextPage: AppPage = 'dashboard', nextAuthSubMode: 'login' | 'register' = 'login', replace = false) => {
      setView(nextView)
      setPage(nextPage)
      if (nextView === 'forgot-password') {
        setAuthInitialMode('forgot')
      } else if (nextView === 'auth') {
        setAuthInitialMode(nextAuthSubMode)
      }

      if (typeof window !== 'undefined') {
        const targetUrl = buildUrlForState(nextView, nextPage, nextAuthSubMode)
        const currentUrl = `${window.location.pathname}${window.location.search}`
        if (targetUrl !== currentUrl) {
          if (replace) {
            window.history.replaceState({ view: nextView, page: nextPage, authMode: nextAuthSubMode }, '', targetUrl)
          } else {
            window.history.pushState({ view: nextView, page: nextPage, authMode: nextAuthSubMode }, '', targetUrl)
          }
        }
      }
    },
    [],
  )

  const refreshSession = useCallback(async () => {
    const s = await api.session()
    if (s.authenticated && s.user) {
      setUser(s.user)
      return s.user
    }
    setUser(null)
    return null
  }, [])

  useEffect(() => {
    const initialLocation = parseLocationState()
    refreshSession()
      .then((u) => {
        if (u) {
          if (initialLocation.view === 'landing') {
            navigate('landing', 'dashboard', 'login', true)
          } else {
            navigate('app', initialLocation.page, 'login', true)
          }
        } else if (initialLocation.view) {
          navigate(initialLocation.view, initialLocation.page, initialLocation.authMode, true)
        } else {
          navigate('landing', 'dashboard', 'login', true)
        }
      })
      .catch(() => {
        setUser(null)
        if (initialLocation.view) {
          navigate(initialLocation.view, initialLocation.page, initialLocation.authMode, true)
        }
      })
      .finally(() => setBootstrapped(true))
  }, [navigate, refreshSession])

  useEffect(() => {
    if (!bootstrapped) return
    const handlePopState = () => {
      setSidebarOpen(false)
      const loc = parseLocationState()
      if (user && (loc.view === 'auth' || loc.view === 'forgot-password')) {
        navigate('app', loc.page, 'login', true)
        return
      }
      if (loc.view) {
        setView(loc.view)
        setPage(loc.page)
        if (loc.view === 'forgot-password') {
          setAuthInitialMode('forgot')
        } else if (loc.view === 'auth') {
          setAuthInitialMode(loc.authMode)
        }
      } else {
        setView(user ? 'app' : 'landing')
        setPage('dashboard')
      }
    }
    window.addEventListener('popstate', handlePopState)
    return () => window.removeEventListener('popstate', handlePopState)
  }, [bootstrapped, navigate, user])

  useEffect(() => {
    if (!sidebarOpen) return
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setSidebarOpen(false)
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [sidebarOpen])

  useEffect(() => {
    if (!bootstrapped) return
    const revalidate = () => {
      if (view !== 'auth' && view !== 'forgot-password') {
        void refreshSession().catch(() => setUser(null))
      }
    }
    window.addEventListener('focus', revalidate)
    return () => window.removeEventListener('focus', revalidate)
  }, [bootstrapped, refreshSession, view])

  const logout = async () => {
    try {
      await api.logout()
    } catch {
      /* ignore */
    }
    setUser(null)
    notify('info', 'Wylogowano z konta.')
  }

  const handleAuthSuccess = (u: User) => {
    setUser(u)
    setAccountDeleteNotice('')
    navigate('app', page)
  }

  const handleAccountDeleted = (message: string) => {
    setUser(null)
    setAccountDeleteNotice(message)
    navigate('landing', 'dashboard')
  }

  const returnToLanding = () => {
    setTestSeed(null)
    setRestoredSession(null)
    setSidebarOpen(false)
    navigate('landing', 'dashboard')
  }

  const openAuthView = (initialMode: 'login' | 'register' = 'login') => {
    navigate('auth', page, initialMode)
  }

  const handleTestPrompt = (variants: Variant[], activeVariant: Variant) => {
    const contentByStyle: Record<Variant['style'], string> = {
      krotki: variants.find((variant) => variant.style === 'krotki')?.content || '',
      rozbudowany: variants.find((variant) => variant.style === 'rozbudowany')?.content || '',
      krok_po_kroku: variants.find((variant) => variant.style === 'krok_po_kroku')?.content || '',
    }
    const slotByStyle: Record<Variant['style'], ExperimentSeed['activeSlot']> = {
      krotki: 'V1',
      rozbudowany: 'V2',
      krok_po_kroku: 'V3',
    }
    contentByStyle[activeVariant.style] = activeVariant.content
    setTestSeed({
      title: 'Porównanie wariantów promptu',
      v1: contentByStyle.krotki,
      v2: contentByStyle.rozbudowany,
      v3: contentByStyle.krok_po_kroku,
      activeSlot: slotByStyle[activeVariant.style],
    })
    navigate('app', 'tests')
  }

  if (!bootstrapped) {
    return (
      <>
        <ToastContainer toasts={toasts} onDismiss={dismissToast} />
        <div className="page-wrap" style={{ padding: 40 }}><p className="loading-inline">Ładowanie PromptLab…</p></div>
      </>
    )
  }

  if (view === 'landing') {
    return (
      <>
        <ToastContainer toasts={toasts} onDismiss={dismissToast} />
        <Landing
          notice={accountDeleteNotice}
          onAuth={(initialMode) => openAuthView(initialMode || 'login')}
          user={user}
          onEnter={(s) => {
            setRestoredSession(null)
            if (s) {
              setSeed(s)
              setFreshKey((k) => k + 1)
            }
            navigate('app', 'dashboard')
          }}
        />
      </>
    )
  }

  if (view === 'auth' || view === 'forgot-password') {
    return (
      <>
        <ToastContainer toasts={toasts} onDismiss={dismissToast} />
        <AuthView
          initialMode={view === 'forgot-password' ? 'forgot' : authInitialMode}
          onModeChange={(nextMode) => {
            if (nextMode === 'forgot') {
              navigate('forgot-password', page, 'login', true)
            } else {
              navigate('auth', page, nextMode, true)
            }
          }}
          onCancel={() => navigate(user ? 'app' : 'landing', page)}
          onHome={returnToLanding}
          onSuccess={handleAuthSuccess}
          onNotify={notify}
        />
      </>
    )
  }

  return (
    <div className="app-shell">
      <ToastContainer toasts={toasts} onDismiss={dismissToast} />
      <div className="mobile-bar">
        <Logo onHome={returnToLanding} />
        <button
          type="button"
          className="icon-button"
          aria-label={sidebarOpen ? 'Zamknij menu nawigacji' : 'Otwórz menu nawigacji'}
          aria-expanded={sidebarOpen}
          aria-controls="workspace-sidebar"
          onClick={() => setSidebarOpen((prev) => !prev)}
        >
          <Menu size={20} />
        </button>
      </div>
      {sidebarOpen && <div className="sidebar-backdrop" onClick={() => setSidebarOpen(false)} aria-hidden="true" />}
      <Sidebar
        page={page}
        setPage={(nextPage) => {
          if (nextPage !== 'tests') setTestSeed(null)
          navigate('app', nextPage)
        }}
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        onNew={() => {
          setSeed(null)
          setRestoredSession(null)
          setTestSeed(null)
          setFreshKey((k) => k + 1)
          navigate('app', 'dashboard')
        }}
        user={user}
        onLogout={logout}
        onLogin={() => openAuthView('login')}
        onHome={returnToLanding}
      />
      {page === 'dashboard' && (
        <Dashboard
          key={freshKey}
          user={user}
          seed={seed}
          restoredSession={restoredSession}
          onNeedAuth={() => openAuthView('login')}
          onTestPrompt={handleTestPrompt}
          onHome={returnToLanding}
          onNotify={notify}
        />
      )}
      {page === 'examples' && (
        <ExamplesPage
          onHome={returnToLanding}
          onUse={(prompt, category) => {
            setSeed({ prompt, category })
            setRestoredSession(null)
            setFreshKey((k) => k + 1)
            navigate('app', 'dashboard')
          }}
        />
      )}
      {page === 'history' && (
        <HistoryPage
          user={user}
          onHome={returnToLanding}
          onNeedAuth={() => openAuthView('login')}
          onNotify={notify}
          onOpen={(session) => {
            setRestoredSession(session)
            setSeed(null)
            setFreshKey((k) => k + 1)
            navigate('app', 'dashboard')
          }}
        />
      )}
      {page === 'tests' && (
        <ExperimentsPage
          user={user}
          onHome={returnToLanding}
          onNeedAuth={() => openAuthView('login')}
          onNotify={notify}
          seed={testSeed || undefined}
        />
      )}
      {page === 'settings' && (
        <SettingsPage
          user={user}
          onLogout={logout}
          onLogin={() => openAuthView('login')}
          onHome={returnToLanding}
          onUserUpdated={(updated) => setUser(updated)}
          onRefreshUser={refreshSession}
          onAccountDeleted={handleAccountDeleted}
          onNotify={notify}
        />
      )}
    </div>
  )
}