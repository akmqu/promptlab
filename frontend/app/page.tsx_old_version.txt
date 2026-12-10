'use client'

import { useEffect, useState, type FormEvent } from 'react'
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
]

const CATEGORIES = ['Marketing', 'Pisanie', 'Programowanie', 'Edukacja', 'Produktywność', 'Tłumaczenie', 'Prezentacje', 'Planowanie', 'Inne']
const GEMINI_UNAVAILABLE_MESSAGE = 'Gemini jest chwilowo niedostępne. Spróbuj ponownie później.'
const CANONICAL_VERSION_LABELS = ['V1', 'V2', 'V3'] as const

type OpStatus = 'idle' | 'submitting' | 'success' | 'validation_error' | 'auth_error' | 'server_error' | 'network_error'
type ExperimentSeed = { title: string; v1: string; v2: string; v3: string; activeSlot: 'V1' | 'V2' | 'V3' }
type ExactScaledScore = { scaledSum: number; count: number }

function Logo({ onHome }: { onHome?: () => void } = {}) {
  const content = (
    <>
      <span className="brand-mark"><Sparkles size={15} /></span>
      <span>Prompt<span className="brand-accent">Lab</span></span>
    </>
  )
  return onHome
    ? <button type="button" className="brand brand-home-button" onClick={onHome} aria-label="Przejdź na stronę startową">{content}</button>
    : <div className="brand">{content}</div>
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
        comparability_note: 'Do wskazania najlepszego wariantu potrzebne są co najmniej dwa warianty z dostępnymi ocenami.',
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

function GeminiErrorToast({ onClose }: { onClose: () => void }) {
  const [isClosing, setIsClosing] = useState(false)

  useEffect(() => {
    const timer = window.setTimeout(() => setIsClosing(true), 6000)
    return () => window.clearTimeout(timer)
  }, [])

  useEffect(() => {
    if (!isClosing) return
    const timer = window.setTimeout(onClose, 180)
    return () => window.clearTimeout(timer)
  }, [isClosing, onClose])

  return (
    <div className={`gemini-error-toast${isClosing ? ' is-closing' : ''}`} role="alert">
      <AlertCircle size={17} aria-hidden="true" />
      <span>{GEMINI_UNAVAILABLE_MESSAGE}</span>
      <button type="button" className="gemini-error-toast-close" onClick={() => setIsClosing(true)} aria-label="Zamknij powiadomienie">
        <X size={17} />
      </button>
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
  page: string
  setPage: (p: string) => void
  onNew: () => void
  open: boolean
  onClose: () => void
  user: User | null
  onLogout: () => void
  onLogin: () => void
  onHome: () => void
}) {
  return (
    <aside className={`sidebar ${open ? 'open' : ''}`}>
      <div className="sidebar-main">
        <div>
          <Logo onHome={onHome} />
          <button className="new-button" onClick={() => { onNew(); onClose() }}>
            <Plus size={16} /> Nowy prompt
          </button>
        </div>
        <nav className="side-nav" aria-label="Główna nawigacja">
          <span className="nav-label">WORKSPACE</span>
          {navItems.map(({ id, label, icon: Icon }) => (
            <button key={id} onClick={() => { setPage(id); onClose() }} className={`nav-item ${page === id ? 'active' : ''}`}>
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
          <button className="profile-action" onClick={user ? onLogout : onLogin} aria-label={user ? 'Wyloguj' : 'Zaloguj'}>
            {user ? <LogOut size={16} /> : <ArrowRight size={16} />}
          </button>
        </div>
      </div>
    </aside>
  )
}

function VariantCard({
  variant, selected, onSelect,
}: {
  variant: Variant
  selected: boolean
  onSelect: () => void
}) {
  const [expanded, setExpanded] = useState(false)
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    await navigator.clipboard?.writeText(variant.content)
    setCopied(true)
    setTimeout(() => setCopied(false), 1200)
  }
  return (
    <article className={`variant ${selected ? 'selected featured' : ''}`}>
      <div className="variant-top">
        <div>
          <div className="variant-title">{variant.name}{selected && <span className="recommended">WYBRANY</span>}</div>
          <p>{variant.explanation}</p>
        </div>
        <button className="icon-button" onClick={() => setExpanded(!expanded)} aria-label={expanded ? 'Zwiń' : 'Rozwiń'}>
          {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        </button>
      </div>
      <div className={`variant-text ${expanded ? 'expanded' : ''}`}>{variant.content}</div>
      <div className="variant-actions">
        <button className="secondary-button" onClick={copy}>{copied ? <Check size={14} /> : <Copy size={14} />} {copied ? 'Skopiowano' : 'Kopiuj'}</button>
        <button className="use-button" onClick={onSelect}>Użyj tego wariantu <ArrowRight size={14} /></button>
      </div>
    </article>
  )
}

function AuthView({
  onSuccess, onCancel,
}: {
  onSuccess: (user: User) => void
  onCancel: () => void
}) {
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [displayName, setDisplayName] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const rules = evaluatePasswordRules(password, password, '', email)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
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
        throw new Error(
          'Logowanie nie utrwaliło sesji. Upewnij się, że frontend korzysta z proxy /api (BACKEND_URL), a nie z innego hosta niż strona.',
        )
      }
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
        <div className="breadcrumbs"><span>PromptLab</span><ChevronRight size={14} /><strong>Konto</strong></div>
        <button className="text-button" onClick={onCancel}>Wróć</button>
      </header>
      <form className="auth-card" onSubmit={submit}>
        <h1>{mode === 'login' ? 'Zaloguj się' : 'Utwórz konto'}</h1>
        <p>Sesja jest przechowywana w bezpiecznym cookie HttpOnly.</p>
        {mode === 'register' && (
          <label>Imię lub nazwa
            <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} required minLength={2} maxLength={120} />
          </label>
        )}
        <label>E-mail
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        </label>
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
        {error && <div className="error-banner"><AlertCircle size={16} /><span>{error}</span></div>}
        <button className="primary-button" type="submit" disabled={loading} style={{ width: '100%' }}>
          {loading ? 'Proszę czekać…' : mode === 'login' ? 'Zaloguj' : 'Zarejestruj'}
        </button>
        <div className="auth-switch">
          {mode === 'login' ? (
            <>Nie masz konta? <button type="button" onClick={() => { setMode('register'); setError('') }}>Zarejestruj się</button></>
          ) : (
            <>Masz już konto? <button type="button" onClick={() => { setMode('login'); setError('') }}>Zaloguj się</button></>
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
  onAuth: () => void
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
        <nav>
          <a href="#how">Jak to działa</a>
          <a href="#features">Możliwości</a>
          <a href="#examples">Przykład</a>
        </nav>
        <div className="landing-actions">
          {!user && <button className="text-button landing-login-button" onClick={onAuth}>Zaloguj się</button>}
          <button className="primary-button" onClick={() => onEnter()}>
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
        <div className="landing-editor" id="examples">
          <div className="landing-editor-head">
            <span>Twój szkic promptu</span>
            <span className="landing-demo">TRYB GOŚCIA</span>
          </div>
          <textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} aria-label="Szkic promptu" />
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
            <button className="primary-button" onClick={startWithPrompt}>
              Ulepsz prompt <Wand2 size={15} />
            </button>
          </div>
          {categoryError && <div id="landing-category-error" className="error-banner" role="alert">{categoryError}</div>}
        </div>
        <div className="info-banner" style={{ maxWidth: 690, margin: '16px auto 0', textAlign: 'left' }}>
          W trybie gościa możesz przejść pełny workflow. Historia i eksperymenty zapisują się dopiero po zalogowaniu.
        </div>
        <div className="transform">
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
  user, seed, restoredSession, onNeedAuth, onTestPrompt, onHome,
}: {
  user: User | null
  seed?: { prompt: string; category: string } | null
  restoredSession?: SessionDetail | null
  onNeedAuth: () => void
  onTestPrompt: (variants: Variant[], activeVariant: Variant) => void
  onHome: () => void
}) {
  const savedAnalysis = parseSavedJson<AnalysisResult>(restoredSession?.analysis_json || null)
  const savedAnswers = parseSavedJson<{ question: string; answer: string }[]>(restoredSession?.clarifying_json || null)
  const savedEvaluation = parseSavedJson<{ scores: EvalScore[]; disclaimer?: string }>(restoredSession?.evaluation_json || null)
  const savedVariants: Variant[] = (restoredSession?.variants || [])
    .filter(hasVariantStyle)
    .map(({ id, ...variant }) => variant)
  const selectedStyle = restoredSession?.variants.find((variant) => variant.id === restoredSession?.selected_variant_id)?.style
  const initialSelected = savedVariants.find((variant) => variant.style === selectedStyle)
    || savedVariants[1]
    || savedVariants[0]
    || null
  const [prompt, setPrompt] = useState(restoredSession?.original_prompt || seed?.prompt || '')
  const [category, setCategory] = useState(restoredSession?.category || seed?.category || '')
  const [context, setContext] = useState(restoredSession?.context || '')
  const [analysis, setAnalysis] = useState<AnalysisResult | null>(savedAnalysis)
  const [answers, setAnswers] = useState<string[]>(savedAnswers?.map((answer) => answer.answer) || [])
  const [skippedQuestions, setSkippedQuestions] = useState(false)
  const [variants, setVariants] = useState<Variant[]>(savedVariants)
  const [selected, setSelected] = useState<Variant | null>(initialSelected)
  const [modifiedStyles, setModifiedStyles] = useState<Set<Variant['style']>>(new Set())
  const [showComparison, setShowComparison] = useState(Boolean(savedEvaluation?.scores?.length))
  const [copiedSelected, setCopiedSelected] = useState(false)
  const [scores, setScores] = useState<EvalScore[] | null>(savedEvaluation?.scores || null)
  const [evaluatedPrompt, setEvaluatedPrompt] = useState<string | null>(savedEvaluation?.scores?.length ? initialSelected?.content || null : null)
  const [disclaimer, setDisclaimer] = useState(savedEvaluation?.disclaimer || '')
  const [loading, setLoading] = useState('')
  const [error, setError] = useState('')
  const [sessionId, setSessionId] = useState<number | null>(restoredSession?.id || null)

  const analyze = async () => {
    if (!CATEGORIES.includes(category)) {
      setError('Wybierz kategorię przed przejściem do następnego kroku.')
      return
    }
    if (!prompt.trim()) return
    setLoading('analyze')
    setError('')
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
      setError(errMsg(err))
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
    if (!analysis) return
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
      setVariants(result.variants)
      setSelected(result.variants[1] || result.variants[0] || null)
      setModifiedStyles(new Set())
      setShowComparison(false)
      setCopiedSelected(false)
      setEvaluatedPrompt(null)
      setSessionId(result.session_id)
      if (user && !result.session_id) {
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
      setError(errMsg(err))
    } finally {
      setLoading('')
    }
  }

  const refine = async (action: 'skroc' | 'formalny' | 'ograniczenia' | 'halucynacje') => {
    if (!selected) return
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
    } catch (err) {
      setError(errMsg(err))
    } finally {
      setLoading('')
    }
  }

  const evaluate = async () => {
    if (!selected) return
    const promptToEvaluate = selected.content
    setShowComparison(true)
    setLoading('evaluate')
    setError('')
    try {
      const result = await api.evaluate({ original_prompt: prompt, improved_prompt: promptToEvaluate })
      setScores(result.scores)
      setDisclaimer(result.disclaimer)
      setEvaluatedPrompt(promptToEvaluate)
    } catch (err) {
      setScores(null)
      setError(errMsg(err))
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
  }

  const copySelectedPrompt = async () => {
    if (!selected) return
    setError('')
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error('Kopiowanie jest niedostępne w tej przeglądarce.')
      }
      await navigator.clipboard.writeText(selected.content)
      setCopiedSelected(true)
      window.setTimeout(() => setCopiedSelected(false), 1200)
    } catch (err) {
      setError(errMsg(err))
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
      {error === GEMINI_UNAVAILABLE_MESSAGE && <GeminiErrorToast onClose={() => setError('')} />}
      <header className="topbar">
        <div className="breadcrumbs"><button type="button" className="breadcrumb-home" onClick={onHome}>PromptLab</button><ChevronRight size={14} /><strong>Dashboard</strong></div>
        {!user && <button className="text-button" onClick={onNeedAuth}>Zaloguj, aby zapisać historię <ArrowRight size={14} /></button>}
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
          <button className="primary-button" onClick={analyze} disabled={loading === 'analyze' || !prompt.trim()}>
            <Wand2 size={16} /> {loading === 'analyze' ? 'Analizuję…' : 'Analizuj prompt'} <ArrowRight size={15} />
          </button>
        </section>

        {error && error !== GEMINI_UNAVAILABLE_MESSAGE && <div className="error-banner">{error}</div>}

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
                <button className="skip-button" onClick={() => generate(true)} disabled={!!loading}>Pomiń krok <X size={14} /></button>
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
                <button className="primary-button" onClick={() => generate(false)} disabled={!!loading}>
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
                <VariantCard key={v.style} variant={v} selected={selected?.style === v.style} onSelect={() => selectVariant(v)} />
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
                <button className="secondary-button" onClick={copySelectedPrompt}>
                  {copiedSelected ? <Check size={14} /> : <Copy size={14} />}
                  {copiedSelected ? 'Skopiowano prompt' : 'Kopiuj prompt'}
                </button>
                <button className="secondary-button" onClick={() => onTestPrompt(variants, selected)}>
                  <TestTube2 size={14} /> Przetestuj w Testach promptów
                </button>
                <button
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

            {showComparison && scores && (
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

            <section className="quick-refinements">
              <div className="quick-refinements-head">
                <div>
                  <h3>Szybkie poprawki</h3>
                  <p>Wybierz zmianę — zaktualizowany tekst pojawi się powyżej.</p>
                </div>
                {loading === 'refine' && <span className="loading-inline" role="status">Aktualizuję aktywny prompt…</span>}
              </div>
              <div className="quick-refinement-grid">
                <button className="quick-refinement-card" disabled={!!loading} onClick={() => refine('skroc')}>
                  <Wand2 size={17} />
                  <span><strong>Skróć</strong><small>Usuwa zbędne słowa i zostawia samą esencję polecenia</small></span>
                </button>
                <button className="quick-refinement-card" disabled={!!loading} onClick={() => refine('formalny')}>
                  <CheckCircle2 size={17} />
                  <span><strong>Zmień ton na formalny</strong><small>Nadaje profesjonalny, biznesowy styl wypowiedzi</small></span>
                </button>
                <button className="quick-refinement-card" disabled={!!loading} onClick={() => refine('ograniczenia')}>
                  <Lightbulb size={17} />
                  <span><strong>Dodaj ograniczenia</strong><small>Doprecyzowuje format, długość i zasady odpowiedzi</small></span>
                </button>
                <button className="quick-refinement-card" disabled={!!loading} onClick={() => refine('halucynacje')}>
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

function ExamplesPage({ onUse }: { onUse: (prompt: string, category: string) => void }) {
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
        <div className="breadcrumbs"><span>PromptLab</span><ChevronRight size={14} /><strong>Przykłady</strong></div>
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
            <div className="search-box"><Search size={16} /><input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Szukaj przykładów…" /></div>
            <select value={category} onChange={(e) => setCategory(e.target.value)}>
              <option>Wszystkie</option>
              {[...new Set(items.map((i) => i.category).concat(CATEGORIES))].map((c) => <option key={c}>{c}</option>)}
            </select>
          </div>
          {error && <div className="error-banner">{error}</div>}
          {loading && <p className="loading-inline">Ładowanie…</p>}
          {!loading && items.length === 0 && <div className="empty-state">Brak przykładów dla wybranych filtrów.</div>}
          {items.map((e, i) => (
            <div className="library-row" key={e.id}>
              <div className="row-number">{String(i + 1).padStart(2, '0')}</div>
              <div className="row-content">
                <div><strong>{e.title}</strong><span className="category">{e.category}</span></div>
                <p>{e.description} — „{e.weak_prompt}”</p>
              </div>
              <button className="secondary-button" onClick={() => onUse(e.weak_prompt, e.category)}>Wypróbuj <ArrowRight size={14} /></button>
            </div>
          ))}
        </div>
      </main>
    </div>
  )
}

function HistoryPage({ user, onOpen, onNeedAuth }: { user: User | null; onOpen: (session: SessionDetail) => void; onNeedAuth: () => void }) {
  const [items, setItems] = useState<SessionSummary[]>([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [openingId, setOpeningId] = useState<number | null>(null)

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

  if (!user) {
    return (
      <div className="page-wrap">
        <header className="topbar"><div className="breadcrumbs"><span>PromptLab</span><ChevronRight size={14} /><strong>Historia</strong></div></header>
        <main className="subpage">
          <div className="empty-state">
            Historia jest dostępna po zalogowaniu.
            <div style={{ marginTop: 14 }}><button className="primary-button" onClick={onNeedAuth}>Zaloguj się</button></div>
          </div>
        </main>
      </div>
    )
  }

  return (
    <div className="page-wrap">
      <header className="topbar"><div className="breadcrumbs"><span>PromptLab</span><ChevronRight size={14} /><strong>Historia</strong></div></header>
      <main className="subpage">
        <div className="page-intro"><div><span className="eyebrow">WORKSPACE</span><h1>Historia promptów</h1><p>Wróć do swoich poprzednich sesji.</p></div></div>
        {error && <div className="error-banner" role="alert">{error}</div>}
        {loading && <p className="loading-inline">Ładowanie…</p>}
        {!loading && items.length === 0 && <div className="empty-state">Brak zapisanych sesji.</div>}
        <div className="library">
          {items.map((item, i) => (
            <div className="library-row" key={item.id}>
              <div className="row-number">{String(i + 1).padStart(2, '0')}</div>
              <div className="row-content">
                <div><strong>{item.title}</strong>{item.category && <span className="category">{item.category}</span>}</div>
                <p>{new Date(item.created_at).toLocaleString('pl-PL')} — {item.original_prompt}</p>
              </div>
              <button className="secondary-button" onClick={() => void openSession(item.id)} disabled={openingId !== null}>
                {openingId === item.id ? 'Otwieranie…' : 'Otwórz'}
              </button>
              <button className="icon-button" aria-label="Usuń" onClick={async () => { await api.deleteHistory(item.id); load() }}><Trash2 size={16} /></button>
            </div>
          ))}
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

function ExperimentsPage({ user, onNeedAuth, seed }: { user: User | null; onNeedAuth: () => void; seed?: ExperimentSeed }) {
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
  const [error, setError] = useState('')
  const [loading, setLoading] = useState('')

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
        <header className="topbar"><div className="breadcrumbs"><span>PromptLab</span><ChevronRight size={14} /><strong>Testy promptów</strong></div></header>
        <main className="subpage"><div className="empty-state">Eksperymenty wymagają konta.<div style={{ marginTop: 14 }}><button className="primary-button" onClick={onNeedAuth}>Zaloguj się</button></div></div></main>
      </div>
    )
  }

  const hasUnsavedChanges = Boolean(
    active &&
    savedSnapshot &&
    (savedSnapshot.v1 !== v1 || savedSnapshot.v2 !== v2 || savedSnapshot.v3 !== v3),
  )

  const handleVersionChange = (setter: (value: string) => void, nextValue: string) => {
    setter(nextValue)
    if (rows !== null || summary !== null) {
      setRows(null)
      setSummary(null)
    }
  }

  const create = async () => {
    setLoading('create')
    setError('')
    try {
      const versions = [
        { label: 'V1' as const, content: v1 },
        { label: 'V2' as const, content: v2 },
        { label: 'V3' as const, content: v3 },
      ].filter((v) => v.content.trim())
      const exp = await api.createExperiment({
        title,
        criteria: ['Jasność celu', 'Kontekst', 'Precyzja instrukcji', 'Format odpowiedzi', 'Kompletność'],
        versions,
      })
      setActive(exp)
      setSavedSnapshot({ title, v1, v2, v3 })
      setRows(null)
      setSummary(null)
      setDisclaimer('')
      load()
    } catch (e) {
      setError(errMsg(e))
    } finally {
      setLoading('')
    }
  }

  const runEval = async () => {
    if (!active || hasUnsavedChanges) return
    setLoading('eval')
    setError('')
    setRows(null)
    setSummary(null)
    try {
      const result = await api.evaluateExperiment(active.id)
      setRows(result.rows)
      setSummary(result.summary)
      setDisclaimer(result.disclaimer)
      load()
    } catch (e) {
      setRows(null)
      setSummary(null)
      setError(errMsg(e))
    } finally {
      setLoading('')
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
      <header className="topbar"><div className="breadcrumbs"><span>PromptLab</span><ChevronRight size={14} /><strong>Testy promptów</strong></div></header>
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
        <section className="editor-card experiment-form-card" aria-label="Formularz testów promptów">
          <div className="section-head compact">
            <div>
              <span className="eyebrow">01 / WERSJE DO PORÓWNANIA</span>
              <h2>Przygotuj warianty promptu</h2>
            </div>
          </div>
          <div className="experiment-form">
            <label className="experiment-field">
              <span className="experiment-field-title">Tytuł eksperymentu</span>
              <input className="form-control" value={title} onChange={(e) => setTitle(e.target.value)} />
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
                    onChange={(e) => handleVersionChange(setVal, e.target.value)}
                    aria-label={`${label} — treść promptu`}
                  />
                </label>
              ))}
            </div>
          </div>
          {hasUnsavedChanges && (
            <div className="warning-banner" role="status" style={{ margin: 0 }}>
              <Info size={16} style={{ flex: 'none', marginTop: 1 }} />
              <span>Treść wariantów została zmieniona — poprzednie podsumowanie wyczyszczono. Kliknij „Zapisz”, a następnie uruchom nową ocenę.</span>
            </div>
          )}
          <div className="experiment-actions">
            <div>
              <strong>Akcje</strong>
              <span>Zapisz i uruchom ocenę przez Gemini</span>
            </div>
            <div className="experiment-action-buttons">
              <button className="secondary-button" onClick={create} disabled={!!loading}>
                {loading === 'create' ? 'Zapisywanie…' : 'Zapisz'}
              </button>
              <button
                className="primary-button"
                onClick={runEval}
                disabled={!active || hasUnsavedChanges || !!loading}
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
                  return (
                    <div className="test-row" key={r.criterion}>
                      <span>{r.criterion}</span>
                      {CANONICAL_VERSION_LABELS.map((k) => {
                        const score = r.scores[k]
                        const hasScore = isValidScore(score)
                        const isRowBest = hasScore && best !== null && score === best
                        return (
                          <span
                            key={k}
                            className={isRowBest ? 'best' : !hasScore ? 'missing-score' : ''}
                            title={r.feedback?.[k] || (!hasScore ? 'Brak oceny dla tego kryterium' : undefined)}
                          >
                            {hasScore ? score : '—'}
                          </span>
                        )
                      })}
                    </div>
                  )
                })}
              </div>
            </div>
          )}
        </section>

        <div className="library" style={{ marginTop: 18 }}>
          {items.map((item) => (
            <div className="library-row" key={item.id}>
              <div className="row-content">
                <div><strong>{item.title}</strong></div>
                <p>{new Date(item.created_at).toLocaleString('pl-PL')} · {item.versions.length} wersje</p>
              </div>
              <button className="secondary-button" onClick={() => {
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
              }}>Otwórz</button>
              <button className="icon-button" onClick={async () => { await api.deleteExperiment(item.id); load() }} aria-label="Usuń"><Trash2 size={16} /></button>
            </div>
          ))}
        </div>
      </main>
    </div>
  )
}

function SettingsPage({
  user,
  onLogout,
  onLogin,
  onUserUpdated,
  onRefreshUser,
  onAccountDeleted,
}: {
  user: User | null
  onLogout: () => void
  onLogin: () => void
  onUserUpdated: (updated: User) => void
  onRefreshUser: () => Promise<User | null>
  onAccountDeleted: (message: string) => void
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
        <div className="breadcrumbs"><span>PromptLab</span><ChevronRight size={14} /><strong>Ustawienia</strong></div>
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
              ? <button className="secondary-button" onClick={onLogout}>Wyloguj</button>
              : <button className="primary-button" onClick={onLogin}>Zaloguj / Zarejestruj</button>}
          </div>
          <div className="setting-row">
            <div><strong>Język interfejsu</strong><span>Interfejs jest dostępny po polsku.</span></div>
            <select disabled defaultValue="Polski"><option>Polski</option></select>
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
                      Mam już token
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
  const [view, setView] = useState<'landing' | 'app' | 'auth'>('landing')
  const [page, setPage] = useState('dashboard')
  const [freshKey, setFreshKey] = useState(0)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [user, setUser] = useState<User | null>(null)
  const [seed, setSeed] = useState<{ prompt: string; category: string } | null>(null)
  const [restoredSession, setRestoredSession] = useState<SessionDetail | null>(null)
  const [testSeed, setTestSeed] = useState<ExperimentSeed | null>(null)
  const [bootstrapped, setBootstrapped] = useState(false)
  const [accountDeleteNotice, setAccountDeleteNotice] = useState('')

  useEffect(() => {
    if (new URLSearchParams(window.location.search).get('page') === 'settings') {
      setPage('settings')
    }
  }, [])

  const refreshSession = async () => {
    const s = await api.session()
    if (s.authenticated && s.user) {
      setUser(s.user)
      return s.user
    }
    setUser(null)
    return null
  }

  useEffect(() => {
    refreshSession()
      .then((u) => { if (u) setView('app') })
      .catch(() => { setUser(null) })
      .finally(() => setBootstrapped(true))
  }, [])

  useEffect(() => {
    if (!bootstrapped) return
    const revalidate = () => {
      if (view !== 'auth') void refreshSession().catch(() => setUser(null))
    }
    window.addEventListener('focus', revalidate)
    return () => window.removeEventListener('focus', revalidate)
  }, [bootstrapped, view])

  const logout = async () => {
    try { await api.logout() } catch { /* ignore */ }
    setUser(null)
  }

  const handleAuthSuccess = async (u: User) => {
    setUser(u)
    setAccountDeleteNotice('')
    setView('app')
  }

  const handleAccountDeleted = (message: string) => {
    setUser(null)
    setPage('dashboard')
    setAccountDeleteNotice(message)
    setView('landing')
  }

  const returnToLanding = () => {
    setPage('dashboard')
    setTestSeed(null)
    setRestoredSession(null)
    setSidebarOpen(false)
    setView('landing')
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
    setPage('tests')
  }

  if (!bootstrapped) {
    return <div className="page-wrap" style={{ padding: 40 }}><p className="loading-inline">Ładowanie PromptLab…</p></div>
  }

  if (view === 'landing') {
    return (
      <Landing
        notice={accountDeleteNotice}
        onAuth={() => setView('auth')}
        user={user}
        onEnter={(s) => {
          setRestoredSession(null)
          if (s) { setSeed(s); setFreshKey((k) => k + 1) }
          setPage('dashboard')
          setView('app')
        }}
      />
    )
  }

  if (view === 'auth') {
    return (
      <AuthView
        onCancel={() => setView(user ? 'app' : 'landing')}
        onSuccess={handleAuthSuccess}
      />
    )
  }

  return (
    <div className="app-shell">
      <div className="mobile-bar">
        <Logo onHome={returnToLanding} />
        <button className="icon-button" aria-label="Otwórz menu" onClick={() => setSidebarOpen(true)}><Menu size={20} /></button>
      </div>
      {sidebarOpen && <div className="sidebar-backdrop" onClick={() => setSidebarOpen(false)} />}
      <Sidebar
        page={page}
        setPage={(nextPage) => {
          if (nextPage !== 'tests') setTestSeed(null)
          setPage(nextPage)
        }}
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        onNew={() => { setSeed(null); setRestoredSession(null); setTestSeed(null); setPage('dashboard'); setFreshKey((k) => k + 1) }}
        user={user}
        onLogout={logout}
        onLogin={() => setView('auth')}
        onHome={returnToLanding}
      />
      {page === 'dashboard' && (
        <Dashboard
          key={freshKey}
          user={user}
          seed={seed}
          restoredSession={restoredSession}
          onNeedAuth={() => setView('auth')}
          onTestPrompt={handleTestPrompt}
          onHome={returnToLanding}
        />
      )}
      {page === 'examples' && (
        <ExamplesPage onUse={(prompt, category) => { setSeed({ prompt, category }); setRestoredSession(null); setPage('dashboard'); setFreshKey((k) => k + 1) }} />
      )}
      {page === 'history' && (
        <HistoryPage
          user={user}
          onNeedAuth={() => setView('auth')}
          onOpen={(session) => {
            setRestoredSession(session)
            setSeed(null)
            setPage('dashboard')
            setFreshKey((k) => k + 1)
          }}
        />
      )}
      {page === 'tests' && <ExperimentsPage user={user} onNeedAuth={() => setView('auth')} seed={testSeed || undefined} />}
      {page === 'settings' && (
        <SettingsPage
          user={user}
          onLogout={logout}
          onLogin={() => setView('auth')}
          onUserUpdated={(updated) => setUser(updated)}
          onRefreshUser={refreshSession}
          onAccountDeleted={handleAccountDeleted}
        />
      )}
    </div>
  )
}