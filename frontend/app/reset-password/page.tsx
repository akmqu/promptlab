'use client'

import Link from 'next/link'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  AlertCircle,
  Check,
  CheckCircle2,
  ChevronRight,
  Eye,
  EyeOff,
  Info,
  KeyRound,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { ApiError, api } from '@/lib/api'

const LOGIN_URL = '/?view=auth'
const FORGOT_PASSWORD_URL = '/?view=forgot-password'

function normalizeTokenCandidate(raw: string): string {
  const trimmed = raw.trim()
  if (!trimmed) return ''

  const hashMatch = trimmed.match(/#(?:.*&)?token=([^&#\s]+)/i)
  if (hashMatch?.[1]) {
    try {
      return decodeURIComponent(hashMatch[1]).trim()
    } catch {
      return hashMatch[1].trim()
    }
  }

  const queryMatch = trimmed.match(/[?&]token=([^&#\s]+)/i)
  if (queryMatch?.[1]) {
    try {
      return decodeURIComponent(queryMatch[1]).trim()
    } catch {
      return queryMatch[1].trim()
    }
  }

  return trimmed
}

function getResetTokenFromUrl(): string | null {
  const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ''))
  const queryParams = new URLSearchParams(window.location.search)
  const candidates = [hashParams.get('token'), queryParams.get('token')]
    .map((token) => token?.trim() ?? '')
    .filter(Boolean)
  const token = candidates.find((candidate) => candidate.length >= 16 && candidate.length <= 256)

  const url = new URL(window.location.href)
  url.hash = ''
  url.searchParams.delete('token')
  window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}`)

  return token ?? (candidates.length > 0 ? '' : null)
}

function evaluatePasswordRules(password: string, confirmPassword: string,) {
  const byteLength = new TextEncoder().encode(password).length
  return {
    minLength: password.length >= 8,
    maxBytes: byteLength <= 72,
    hasLower: /[a-z\p{Ll}]/u.test(password),
    hasUpper: /[A-Z\p{Lu}]/u.test(password),
    hasDigitOrSymbol: /[0-9]|[^A-Za-z0-9\p{L}]/u.test(password),
    noControlChars: !/[\x00\r\n]/.test(password) && (password.length === 0 || password.trim().length > 0),
    matchesConfirm: password.length > 0 && password === confirmPassword,
  }
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return 'Wystąpił nieoczekiwany błąd. Spróbuj ponownie później.'
}

export default function ResetPasswordPage() {
  const [token, setToken] = useState('')
  const [tokenFromUrl, setTokenFromUrl] = useState(false)
  const [urlTokenInvalid, setUrlTokenInvalid] = useState(false)
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showNew, setShowNew] = useState(false)
  const [showConfirm, setShowConfirm] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [successMessage, setSuccessMessage] = useState('')
  const initialized = useRef(false)

  useEffect(() => {
    if (initialized.current) return
    initialized.current = true

    const parsed = getResetTokenFromUrl()
    if (parsed === null) {
      return
    }
    if (!parsed) {
      setUrlTokenInvalid(true)
      return
    }
    setToken(parsed)
    setTokenFromUrl(true)
  }, [])

  const rules = evaluatePasswordRules(newPassword, confirmPassword)
  const cleanedToken = normalizeTokenCandidate(token)
  const isTokenValid = cleanedToken.length >= 16 && cleanedToken.length <= 256
  const isPasswordValid =
    rules.minLength &&
    rules.maxBytes &&
    rules.hasLower &&
    rules.hasUpper &&
    rules.hasDigitOrSymbol &&
    rules.noControlChars &&
    rules.matchesConfirm

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (submitting) return
    setError('')

    if (!isTokenValid) {
      setError('Wpisz poprawny jednorazowy kod resetowania hasła z wiadomości e-mail (co najmniej 16 znaków).')
      return
    }
    if (!isPasswordValid) {
      setError('Nowe hasło nie spełnia wszystkich wymagań bezpieczeństwa lub potwierdzenie nie jest zgodne.')
      return
    }

    setSubmitting(true)
    try {
      const result = await api.resetPassword({
        token: cleanedToken,
        new_password: newPassword,
        confirm_password: confirmPassword,
      })
      setToken('')
      setNewPassword('')
      setConfirmPassword('')
      setShowNew(false)
      setShowConfirm(false)
      setSuccessMessage(result.message)
    } catch (err: unknown) {
      setError(errorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="verify-page">
      <header className="topbar">
        <div className="breadcrumbs">
          <Link href="/" className="brand" style={{ paddingLeft: 0 }}>
            <span className="brand-mark"><Sparkles size={15} /></span>
            <span>Prompt<span className="brand-accent">Lab</span></span>
          </Link>
          <ChevronRight size={14} />
          <strong>Resetowanie hasła</strong>
        </div>
        <Link href={LOGIN_URL} className="text-button">
          Powrót do logowania
        </Link>
      </header>

      <main className="verify-card" aria-live="polite">
        {successMessage ? (
          <>
            <span className="eyebrow">HASŁO ZAKTUALIZOWANE</span>
            <h1>Nowe hasło zostało zapisane</h1>
            <div className="success-banner" role="status">
              <CheckCircle2 size={18} style={{ flex: 'none', marginTop: 1 }} />
              <span>{successMessage}</span>
            </div>
            <div className="verify-actions">
              <Link href={LOGIN_URL} className="primary-button">
                Przejdź do logowania
              </Link>
              <Link href="/" className="secondary-button">
                Strona główna
              </Link>
            </div>
          </>
        ) : (
          <>
            <span className="eyebrow">ODZYSKIWANIE DOSTĘPU</span>
            <h1>Ustaw nowe hasło</h1>
            <p>
              Wprowadź nowe hasło do swojego konta PromptLab. Po zapisaniu wszystkie wcześniejsze aktywne sesje zostaną wylogowane.
            </p>

            {urlTokenInvalid && (
              <div className="error-banner" role="alert">
                <AlertCircle size={18} style={{ flex: 'none', marginTop: 1 }} />
                <span>Link resetowania hasła jest niekompletny lub nieprawidłowy. Wklej kod z wiadomości e-mail poniżej.</span>
              </div>
            )}

            {tokenFromUrl && (
              <div className="info-banner" role="status">
                <ShieldCheck size={18} style={{ flex: 'none', marginTop: 1 }} />
                <div style={{ flex: 1 }}>
                  <span>Kod resetowania hasła został automatycznie odczytany z linku.</span>
                  <div style={{ marginTop: 8 }}>
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => {
                        setTokenFromUrl(false)
                        setToken('')
                      }}
                    >
                      Wpisz inny kod ręcznie
                    </button>
                  </div>
                </div>
              </div>
            )}

            <form onSubmit={handleSubmit} noValidate>
              {!tokenFromUrl && (
                <label className="verify-field-label" htmlFor="reset-token-input">
                  Jednorazowy kod resetowania hasła
                  <input
                    id="reset-token-input"
                    type="text"
                    className="verify-input"
                    value={token}
                    onChange={(e) => {
                      setToken(e.target.value)
                      if (error) setError('')
                    }}
                    placeholder="Wklej kod z wiadomości e-mail…"
                    autoComplete="off"
                    spellCheck={false}
                    disabled={submitting}
                    required
                  />
                </label>
              )}

              <label className="verify-field-label" htmlFor="reset-new-password">
                Nowe hasło
                <div className="password-field-wrap">
                  <input
                    id="reset-new-password"
                    type={showNew ? 'text' : 'password'}
                    value={newPassword}
                    onChange={(e) => {
                      setNewPassword(e.target.value)
                      if (error) setError('')
                    }}
                    autoComplete="new-password"
                    maxLength={128}
                    disabled={submitting}
                    required
                  />
                  <button
                    type="button"
                    className="password-toggle-btn"
                    onClick={() => setShowNew((prev) => !prev)}
                    aria-label={showNew ? 'Ukryj nowe hasło' : 'Pokaż nowe hasło'}
                  >
                    {showNew ? <EyeOff size={15} /> : <Eye size={15} />}
                  </button>
                </div>
              </label>

              <label className="verify-field-label" htmlFor="reset-confirm-password">
                Potwierdź nowe hasło
                <div className="password-field-wrap">
                  <input
                    id="reset-confirm-password"
                    type={showConfirm ? 'text' : 'password'}
                    value={confirmPassword}
                    onChange={(e) => {
                      setConfirmPassword(e.target.value)
                      if (error) setError('')
                    }}
                    autoComplete="new-password"
                    maxLength={128}
                    disabled={submitting}
                    required
                  />
                  <button
                    type="button"
                    className="password-toggle-btn"
                    onClick={() => setShowConfirm((prev) => !prev)}
                    aria-label={showConfirm ? 'Ukryj potwierdzenie hasła' : 'Pokaż potwierdzenie hasła'}
                  >
                    {showConfirm ? <EyeOff size={15} /> : <Eye size={15} />}
                  </button>
                </div>
              </label>

              <div className="password-rules" aria-label="Wymagania dotyczące nowego hasła" style={{ marginBottom: 16 }}>
                <span className={`password-rule ${rules.minLength && rules.maxBytes ? 'ok' : 'pending'}`}>
                  {rules.minLength && rules.maxBytes ? <Check size={13} /> : <Info size={13} />} Min. 8 znaków (maks. 72 bajty)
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
                <span className={`password-rule ${rules.matchesConfirm ? 'ok' : 'pending'}`}>
                  {rules.matchesConfirm ? <Check size={13} /> : <Info size={13} />} Zgodne potwierdzenie
                </span>
              </div>

              {error && (
                <div className="error-banner" role="alert">
                  <AlertCircle size={18} style={{ flex: 'none', marginTop: 1 }} />
                  <span>{error}</span>
                </div>
              )}

              <div className="verify-actions">
                <button
                  type="submit"
                  className="primary-button"
                  disabled={submitting || !isTokenValid || !isPasswordValid}
                >
                  <KeyRound size={15} />
                  {submitting ? 'Zapisywanie hasła…' : 'Ustaw nowe hasło'}
                </button>
                <Link href={LOGIN_URL} className="secondary-button">
                  Powrót do logowania
                </Link>
              </div>

              <div style={{ marginTop: 16 }}>
                <Link href={FORGOT_PASSWORD_URL} className="auth-link-button">
                  Nie masz kodu lub wygasł? Wyślij nowy link
                </Link>
              </div>
            </form>
          </>
        )}
      </main>
    </div>
  )
}