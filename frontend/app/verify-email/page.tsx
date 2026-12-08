'use client'

import Link from 'next/link'
import { useEffect, useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, ChevronRight, LoaderCircle } from 'lucide-react'
import { ApiError, api } from '@/lib/api'

type VerificationState =
  | { status: 'loading' }
  | { status: 'missing' }
  | { status: 'invalid' }
  | { status: 'success'; message: string }
  | { status: 'error'; message: string }

const SETTINGS_URL = '/?page=settings'

function getVerificationToken(): string | null {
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
  const verificationStarted = useRef(false)

  useEffect(() => {
    if (verificationStarted.current) return
    verificationStarted.current = true

    const token = getVerificationToken()
    if (token === null) {
      setVerification({ status: 'missing' })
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

  return (
    <div className="verify-page">
      <header className="topbar">
        <div className="breadcrumbs">
          <Link href="/" className="brand">
            Prompt<span className="brand-accent">Lab</span>
          </Link>
          <ChevronRight size={14} />
          <strong>Weryfikacja adresu e-mail</strong>
        </div>
      </header>

      <main className="verify-card" aria-live="polite">
        {verification.status === 'loading' && (
          <>
            <LoaderCircle size={24} aria-hidden="true" />
            <h1>Weryfikujemy adres e-mail</h1>
            <p>Trwa sprawdzanie jednorazowego linku. To może chwilę potrwać.</p>
            <p className="loading-inline" role="status">Proszę czekać…</p>
          </>
        )}

        {verification.status === 'missing' && (
          <>
            <AlertCircle size={24} aria-hidden="true" />
            <h1>Brak tokenu weryfikacyjnego</h1>
            <div className="info-banner" role="alert">
              Link nie zawiera tokenu. Otwórz pełny link z wiadomości lub poproś o wysłanie nowego.
            </div>
            <Link className="primary-button" href={SETTINGS_URL} style={{ textDecoration: 'none' }}>
              Wróć do ustawień konta
            </Link>
          </>
        )}

        {verification.status === 'invalid' && (
          <>
            <AlertCircle size={24} aria-hidden="true" />
            <h1>Nieprawidłowy link weryfikacyjny</h1>
            <div className="error-banner" role="alert">
              Token jest nieprawidłowy lub ma nieoczekiwany format. Poproś o wysłanie nowego linku.
            </div>
            <Link className="primary-button" href={SETTINGS_URL} style={{ textDecoration: 'none' }}>
              Wróć do ustawień konta
            </Link>
          </>
        )}

        {verification.status === 'success' && (
          <>
            <CheckCircle2 size={24} aria-hidden="true" />
            <h1>Adres e-mail potwierdzony</h1>
            <div className="success-banner" role="status">{verification.message}</div>
            <Link className="primary-button" href={SETTINGS_URL} style={{ textDecoration: 'none' }}>
              Przejdź do ustawień konta
            </Link>
          </>
        )}

        {verification.status === 'error' && (
          <>
            <AlertCircle size={24} aria-hidden="true" />
            <h1>Nie udało się potwierdzić adresu e-mail</h1>
            <div className="error-banner" role="alert">{verification.message}</div>
            <p>Link mógł wygasnąć lub został już wykorzystany. W ustawieniach konta możesz poprosić o nowy.</p>
            <Link className="primary-button" href={SETTINGS_URL} style={{ textDecoration: 'none' }}>
              Wróć do ustawień konta
            </Link>
          </>
        )}
      </main>
    </div>
  )
}
