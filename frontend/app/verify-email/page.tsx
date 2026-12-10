'use client'

import Link from 'next/link'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { AlertCircle, CheckCircle2, ChevronRight, KeyRound, LoaderCircle, Sparkles } from 'lucide-react'
import { ApiError, api } from '@/lib/api'

type VerificationState =
  | { status: 'loading' }
  | { status: 'manual' }
  | { status: 'invalid' }
  | { status: 'success'; message: string }
  | { status: 'error'; message: string }

const SETTINGS_URL = '/?page=settings'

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

function getVerificationTokenFromUrl(): string | null {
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

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return 'Wystąpił nieoczekiwany błąd. Spróbuj ponownie później.'
}

export default function VerifyEmailPage() {
  const [verification, setVerification] = useState<VerificationState>({ status: 'loading' })
  const [manualToken, setManualToken] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState('')
  const verificationStarted = useRef(false)

  useEffect(() => {
    if (verificationStarted.current) return
    verificationStarted.current = true

    const token = getVerificationTokenFromUrl()
    if (token === null) {
      setVerification({ status: 'manual' })
      return
    }
    if (!token) {
      setVerification({ status: 'invalid' })
      return
    }

    void api
      .verifyEmail({ token })
      .then((result) => setVerification({ status: 'success', message: result.message }))
      .catch((error: unknown) =>
        setVerification({ status: 'error', message: errorMessage(error) }),
      )
  }, [])

  const handleManualSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (submitting) return
    setFormError('')

    const cleanedToken = normalizeTokenCandidate(manualToken)
    if (cleanedToken.length < 16 || cleanedToken.length > 256) {
      setFormError('Wpisz poprawny jednorazowy kod weryfikacyjny z wiadomości e-mail (co najmniej 16 znaków).')
      return
    }

    setSubmitting(true)
    try {
      const result = await api.verifyEmail({ token: cleanedToken })
      setManualToken('')
      setVerification({ status: 'success', message: result.message })
    } catch (error: unknown) {
      setFormError(errorMessage(error))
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
          <strong>Weryfikacja adresu e-mail</strong>
        </div>
        <Link href={SETTINGS_URL} className="text-button">
          Przejdź do Ustawień
        </Link>
      </header>

      <main className="verify-card" aria-live="polite">
        {verification.status === 'loading' && (
          <>
            <span className="eyebrow">WERYFIKACJA KONTA</span>
            <h1>Potwierdzanie adresu e-mail…</h1>
            <p style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <LoaderCircle size={18} aria-hidden="true" />
              <span>Trwa sprawdzanie jednorazowego linku weryfikacyjnego.</span>
            </p>
          </>
        )}

        {verification.status === 'success' && (
          <>
            <span className="eyebrow">WERYFIKACJA ZAKOŃCZONA</span>
            <h1>Adres e-mail został potwierdzony</h1>
            <div className="success-banner" role="status">
              <CheckCircle2 size={18} style={{ flex: 'none', marginTop: 1 }} />
              <span>{verification.message}</span>
            </div>
            <div className="verify-actions">
              <Link href={SETTINGS_URL} className="primary-button">
                Przejdź do Ustawień
              </Link>
              <Link href="/" className="secondary-button">
                Otwórz PromptLab
              </Link>
            </div>
          </>
        )}

        {verification.status !== 'loading' && verification.status !== 'success' && (
          <>
            <span className="eyebrow">WERYFIKACJA KONTA</span>
            <h1>Potwierdź swój adres e-mail</h1>
            <p>
              Wklej jednorazowy kod weryfikacyjny z wiadomości e-mail (możesz też wkleić cały link z wiadomości).
            </p>

            {verification.status === 'invalid' && (
              <div className="error-banner" role="alert">
                <AlertCircle size={18} style={{ flex: 'none', marginTop: 1 }} />
                <span>Link weryfikacyjny jest niekompletny lub nieprawidłowy. Wklej kod ręcznie poniżej.</span>
              </div>
            )}

            {verification.status === 'error' && (
              <div className="error-banner" role="alert">
                <AlertCircle size={18} style={{ flex: 'none', marginTop: 1 }} />
                <span>{verification.message}</span>
              </div>
            )}

            <form onSubmit={handleManualSubmit} noValidate>
              <label className="verify-field-label" htmlFor="verification-token-input">
                Jednorazowy kod weryfikacyjny
                <input
                  id="verification-token-input"
                  type="text"
                  className="verify-input"
                  value={manualToken}
                  onChange={(e) => {
                    setManualToken(e.target.value)
                    if (formError) setFormError('')
                  }}
                  placeholder="Wklej kod z wiadomości e-mail…"
                  autoComplete="off"
                  spellCheck={false}
                  disabled={submitting}
                  required
                />
              </label>

              {formError && (
                <div className="error-banner" role="alert">
                  <AlertCircle size={18} style={{ flex: 'none', marginTop: 1 }} />
                  <span>{formError}</span>
                </div>
              )}

              <div className="verify-actions">
                <button type="submit" className="primary-button" disabled={submitting || !manualToken.trim()}>
                  <KeyRound size={15} />
                  {submitting ? 'Potwierdzanie…' : 'Potwierdź adres e-mail'}
                </button>
                <Link href={SETTINGS_URL} className="secondary-button">
                  Wróć do Ustawień
                </Link>
              </div>
            </form>
          </>
        )}
      </main>
    </div>
  )
}