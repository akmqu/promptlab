from __future__ import annotations

from datetime import timedelta
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import ensure_utc_naive, get_db, utc_now
from app.deps import get_current_user, get_current_user_optional
from app.models import EmailVerificationToken, PasswordResetToken, User
from app.schemas import (
    AccountDeleteRequest,
    EmailVerifyRequest,
    EmailVerifyResponse,
    ForgotPasswordRequest,
    MessageOut,
    PasswordChangeRequest,
    PasswordChangeResponse,
    ResendVerificationRequest,
    ResendVerificationResponse,
    ResetPasswordRequest,
    UserCreate,
    UserLogin,
    UserOut,
)
from app.security import (
    apply_progressive_delay,
    check_rate_limit,
    create_session_token,
    enforce_rate_limit,
    generate_verification_token,
    get_client_ip,
    hash_password,
    hash_verification_token,
    record_rate_limit_hit,
    reset_rate_limit,
    validate_password_policy,
    verify_dummy_password,
    verify_password,
)
from app.services.email import (
    EmailDeliveryError,
    EmailNotConfiguredError,
    send_password_reset_email,
    send_verification_email,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookie(response: Response, user_id: int, session_version: int) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.session_cookie_name,
        value=create_session_token(user_id, session_version=session_version),
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
        max_age=settings.session_max_age_seconds,
        path="/",
    )


def _issue_verification_token_and_send(db: Session, user: User) -> None:
    settings = get_settings()
    now = utc_now()

    db.execute(
        update(EmailVerificationToken)
        .where(
            EmailVerificationToken.user_id == user.id,
            EmailVerificationToken.used_at.is_(None),
            EmailVerificationToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )

    raw_token, token_hash = generate_verification_token()
    expires_at = now + timedelta(seconds=settings.email_verification_ttl_seconds)
    token_row = EmailVerificationToken(
        user_id=user.id,
        email=user.email,
        token_hash=token_hash,
        expires_at=expires_at,
    )
    db.add(token_row)
    db.flush()

    expires_hours = max(1, settings.email_verification_ttl_seconds // 3600)
    try:
        send_verification_email(
            recipient_email=user.email,
            display_name=user.display_name,
            raw_token=raw_token,
            expires_hours=expires_hours,
        )
    except Exception:
        db.rollback()
        raise

    db.commit()


def _issue_password_reset_token_and_send(db: Session, user: User) -> None:
    settings = get_settings()
    now = utc_now()

    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used.is_(False),
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )

    raw_token, token_hash = generate_verification_token()
    expires_at = now + timedelta(seconds=settings.password_reset_ttl_seconds)
    token_row = PasswordResetToken(
        user_id=user.id,
        email=user.email,
        token_hash=token_hash,
        expires_at=expires_at,
        used=False,
    )
    db.add(token_row)
    db.flush()

    expires_minutes = max(1, settings.password_reset_ttl_seconds // 60)
    try:
        send_password_reset_email(
            recipient_email=user.email,
            display_name=user.display_name,
            raw_token=raw_token,
            expires_minutes=expires_minutes,
        )
    except Exception:
        db.rollback()
        raise

    db.commit()


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(
    payload: UserCreate,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> User:
    client_ip = get_client_ip(request)
    enforce_rate_limit(
        key=f"register:ip:{client_ip}",
        max_attempts=10,
        window_seconds=3600,
        detail="Przekroczono limit prób rejestracji.",
    )

    email = payload.email.lower().strip()
    existing = db.scalar(select(User).where(User.email == email))
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Konto z tym e-mailem już istnieje")

    user = User(
        email=email,
        display_name=payload.display_name,
        password_hash=hash_password(payload.password),
        email_verified=False,
        session_version=1,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    settings = get_settings()
    if settings.smtp_configured:
        try:
            _issue_verification_token_and_send(db, user)
        except (EmailNotConfiguredError, EmailDeliveryError):
            logger.warning("Initial verification email not delivered for user_id=%s", user.id)

    _set_session_cookie(response, user.id, user.session_version)
    return user


@router.post("/login", response_model=UserOut)
def login(
    payload: UserLogin,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> User:
    email = payload.email.lower().strip()
    client_ip = get_client_ip(request)

    ip_key = f"login:ip:{client_ip}"
    account_ip_key = f"login:account:{client_ip}:{email}"
    account_global_key = f"login:account-global:{email}"
    window_seconds = 900

    check_rate_limit(
        key=ip_key,
        max_attempts=20,
        window_seconds=window_seconds,
        detail="Zbyt wiele nieudanych prób logowania z tego adresu.",
    )
    check_rate_limit(
        key=account_ip_key,
        max_attempts=8,
        window_seconds=window_seconds,
        detail="Zbyt wiele nieudanych prób logowania na to konto.",
    )
    check_rate_limit(
        key=account_global_key,
        max_attempts=15,
        window_seconds=window_seconds,
        detail="Zbyt wiele nieudanych prób logowania na to konto.",
    )

    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        verify_dummy_password(payload.password)
        ip_failures = record_rate_limit_hit(ip_key, window_seconds)
        account_ip_failures = record_rate_limit_hit(account_ip_key, window_seconds)
        account_global_failures = record_rate_limit_hit(account_global_key, window_seconds)
        apply_progressive_delay(max(account_ip_failures, account_global_failures, ip_failures // 3))
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Nieprawidłowy e-mail lub hasło")

    if not verify_password(payload.password, user.password_hash):
        ip_failures = record_rate_limit_hit(ip_key, window_seconds)
        account_ip_failures = record_rate_limit_hit(account_ip_key, window_seconds)
        account_global_failures = record_rate_limit_hit(account_global_key, window_seconds)
        apply_progressive_delay(max(account_ip_failures, account_global_failures, ip_failures // 3))
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Nieprawidłowy e-mail lub hasło")

    reset_rate_limit(account_ip_key)
    reset_rate_limit(account_global_key)

    _set_session_cookie(response, user.id, user.session_version)
    return user


@router.post("/logout", response_model=MessageOut)
def logout(response: Response) -> MessageOut:
    settings = get_settings()
    response.delete_cookie(settings.session_cookie_name, path="/")
    return MessageOut(message="Wylogowano")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> User:
    return user


@router.get("/session")
def session_status(user: User | None = Depends(get_current_user_optional)) -> dict:
    if user is None:
        return {"authenticated": False, "user": None}
    return {
        "authenticated": True,
        "user": UserOut.model_validate(user).model_dump(mode="json"),
    }


@router.post("/change-password", response_model=PasswordChangeResponse)
def change_password(
    payload: PasswordChangeRequest,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PasswordChangeResponse:
    client_ip = get_client_ip(request)
    enforce_rate_limit(
        key=f"change-password:user:{user.id}",
        max_attempts=5,
        window_seconds=900,
        detail="Zbyt wiele prób zmiany hasła.",
    )
    enforce_rate_limit(
        key=f"change-password:ip:{client_ip}",
        max_attempts=15,
        window_seconds=900,
        detail="Zbyt wiele prób zmiany hasła z tego adresu.",
    )

    try:
        validate_password_policy(payload.new_password, email=user.email)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Aktualne hasło jest nieprawidłowe.",
        )

    now = utc_now()
    user.password_hash = hash_password(payload.new_password)
    user.password_changed_at = now
    user.session_version = (user.session_version or 1) + 1
    db.commit()
    db.refresh(user)

    _set_session_cookie(response, user.id, user.session_version)
    return PasswordChangeResponse(
        message="Hasło zostało zmienione. Pozostałe aktywne sesje zostały wylogowane.",
        user=UserOut.model_validate(user),
    )


@router.post("/forgot-password", response_model=MessageOut)
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageOut:
    settings = get_settings()
    client_ip = get_client_ip(request)
    normalized_email = payload.email.lower().strip()

    enforce_rate_limit(
        key=f"forgot-password:ip:{client_ip}",
        max_attempts=10,
        window_seconds=900,
        detail="Zbyt wiele prób resetowania hasła.",
    )
    enforce_rate_limit(
        key=f"forgot-password:email:{normalized_email}",
        max_attempts=3,
        window_seconds=900,
        detail="Osiągnięto limit żądań resetowania hasła dla tego adresu e-mail.",
    )

    neutral_message = (
        "Jeśli podany adres e-mail jest powiązany z kontem w PromptLab, "
        "wysłaliśmy wiadomość z linkiem i kodem do ustawienia nowego hasła."
    )

    target_user = db.scalar(select(User).where(User.email == normalized_email))
    if target_user is not None and settings.smtp_configured:
        latest_active = db.scalar(
            select(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == target_user.id,
                PasswordResetToken.used.is_(False),
                PasswordResetToken.used_at.is_(None),
                PasswordResetToken.revoked_at.is_(None),
            )
            .order_by(PasswordResetToken.created_at.desc())
        )
        now = utc_now()
        can_send = True
        if latest_active is not None:
            created_at = ensure_utc_naive(latest_active.created_at)
            if created_at is not None:
                elapsed = (now - created_at).total_seconds()
                if elapsed < settings.password_reset_resend_cooldown_seconds:
                    can_send = False
        if can_send:
            try:
                _issue_password_reset_token_and_send(db, target_user)
            except (EmailNotConfiguredError, EmailDeliveryError):
                logger.warning("Password reset email delivery failed for user_id=%s", target_user.id)

    return MessageOut(message=neutral_message)


@router.post("/reset-password", response_model=MessageOut)
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> MessageOut:
    client_ip = get_client_ip(request)
    enforce_rate_limit(
        key=f"reset-password:ip:{client_ip}",
        max_attempts=10,
        window_seconds=900,
        detail="Zbyt wiele prób ustawienia nowego hasła.",
    )

    token_hash = hash_verification_token(payload.token)
    token_row = db.scalar(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash)
    )
    if token_row is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Link lub kod resetowania hasła jest nieprawidłowy lub nie istnieje.",
        )

    now = utc_now()
    if token_row.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ten kod resetowania hasła został unieważniony przez wygenerowanie nowszego żądania.",
        )

    if token_row.used or token_row.used_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ten kod resetowania hasła został już wcześniej wykorzystany.",
        )

    expires_at = ensure_utc_naive(token_row.expires_at)
    if expires_at is None or expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kod resetowania hasła wygasł. Wyślij nowe żądanie resetu hasła.",
        )

    user = db.get(User, token_row.user_id)
    if user is None or user.email.lower().strip() != token_row.email.lower().strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nie można zresetować hasła z powodu niezgodności danych konta.",
        )

    try:
        validate_password_policy(payload.new_password, email=user.email)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    claim_result = db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.id == token_row.id,
            PasswordResetToken.used.is_(False),
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.revoked_at.is_(None),
            PasswordResetToken.expires_at > now,
        )
        .values(used=True, used_at=now)
    )
    if claim_result.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kod resetowania hasła został już wykorzystany lub wygasł.",
        )

    user.password_hash = hash_password(payload.new_password)
    user.password_changed_at = now
    user.session_version = (user.session_version or 1) + 1

    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.id != token_row.id,
            PasswordResetToken.used.is_(False),
            PasswordResetToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )

    db.commit()

    normalized_email = user.email.lower().strip()
    reset_rate_limit(f"login:account:{client_ip}:{normalized_email}")
    reset_rate_limit(f"login:account-global:{normalized_email}")

    settings = get_settings()
    response.delete_cookie(settings.session_cookie_name, path="/")
    return MessageOut(
        message="Hasło zostało ustawione. Wszystkie wcześniejsze sesje zostały wylogowane — możesz zalogować się nowym hasłem."
    )


@router.delete("/account", response_model=MessageOut)
def delete_account(
    payload: AccountDeleteRequest,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageOut:
    client_ip = get_client_ip(request)
    enforce_rate_limit(
        key=f"delete-account:user:{user.id}",
        max_attempts=5,
        window_seconds=900,
        detail="Zbyt wiele prób usunięcia konta.",
    )
    enforce_rate_limit(
        key=f"delete-account:ip:{client_ip}",
        max_attempts=15,
        window_seconds=900,
        detail="Zbyt wiele prób usunięcia konta z tego adresu.",
    )

    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Aktualne hasło jest nieprawidłowe. Konto nie zostało usunięte.",
        )

    db.delete(user)
    db.commit()

    settings = get_settings()
    response.delete_cookie(settings.session_cookie_name, path="/")
    return MessageOut(message="Konto i powiązane dane zostały trwale usunięte.")


@router.post("/verify-email", response_model=EmailVerifyResponse)
def verify_email(
    payload: EmailVerifyRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> EmailVerifyResponse:
    client_ip = get_client_ip(request)
    enforce_rate_limit(
        key=f"verify-email:ip:{client_ip}",
        max_attempts=15,
        window_seconds=900,
        detail="Zbyt wiele prób weryfikacji adresu e-mail.",
    )

    token_hash = hash_verification_token(payload.token)
    token_row = db.scalar(
        select(EmailVerificationToken).where(EmailVerificationToken.token_hash == token_hash)
    )
    if token_row is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Link potwierdzający jest nieprawidłowy lub nie istnieje.",
        )

    now = utc_now()
    if token_row.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ten link potwierdzający został unieważniony przez wygenerowanie nowszego linku.",
        )

    if token_row.used_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ten link potwierdzający został już wcześniej wykorzystany.",
        )

    expires_at = ensure_utc_naive(token_row.expires_at)
    if expires_at is None or expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Link potwierdzający wygasł. Wyślij nową wiadomość weryfikacyjną.",
        )

    claim_result = db.execute(
        update(EmailVerificationToken)
        .where(
            EmailVerificationToken.id == token_row.id,
            EmailVerificationToken.used_at.is_(None),
            EmailVerificationToken.revoked_at.is_(None),
            EmailVerificationToken.expires_at > now,
        )
        .values(used_at=now)
    )
    if claim_result.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Link potwierdzający został już wykorzystany lub wygasł.",
        )

    user = db.get(User, token_row.user_id)
    if user is None or user.email.lower().strip() != token_row.email.lower().strip():
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nie można potwierdzić adresu e-mail z powodu niezgodności danych konta.",
        )

    if not user.email_verified:
        user.email_verified = True
        user.email_verified_at = now

    db.commit()
    db.refresh(user)

    return EmailVerifyResponse(
        message="Adres e-mail został pomyślnie potwierdzony.",
        email_verified=True,
        email_verified_at=user.email_verified_at,
    )


@router.post("/resend-verification", response_model=ResendVerificationResponse)
def resend_verification(
    request: Request,
    payload: ResendVerificationRequest | None = None,
    current_user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> ResendVerificationResponse:
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(
        key=f"resend-verify:ip:{client_ip}",
        max_attempts=10,
        window_seconds=900,
        detail="Zbyt wiele prób wysłania wiadomości weryfikacyjnej.",
    )

    if current_user is not None:
        enforce_rate_limit(
            key=f"resend-verify:user:{current_user.id}",
            max_attempts=3,
            window_seconds=900,
            detail="Osiągnięto limit ponownego wysyłania wiadomości weryfikacyjnej.",
        )

        if current_user.email_verified:
            return ResendVerificationResponse(
                message="Twój adres e-mail jest już potwierdzony.",
                sent=False,
                already_verified=True,
                cooldown_seconds=0,
            )

        latest_active = db.scalar(
            select(EmailVerificationToken)
            .where(
                EmailVerificationToken.user_id == current_user.id,
                EmailVerificationToken.used_at.is_(None),
                EmailVerificationToken.revoked_at.is_(None),
            )
            .order_by(EmailVerificationToken.created_at.desc())
        )
        now = utc_now()
        if latest_active is not None:
            created_at = ensure_utc_naive(latest_active.created_at)
            if created_at is not None:
                elapsed = (now - created_at).total_seconds()
                cooldown = settings.email_verification_resend_cooldown_seconds
                if elapsed < cooldown:
                    wait_seconds = max(1, int(cooldown - elapsed))
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"Wiadomość została niedawno wysłana. Odczekaj {wait_seconds} s przed kolejną próbą.",
                        headers={"Retry-After": str(wait_seconds)},
                    )

        try:
            _issue_verification_token_and_send(db, current_user)
        except EmailNotConfiguredError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Usługa wysyłki wiadomości e-mail nie jest obecnie skonfigurowana po stronie serwera.",
            ) from exc
        except EmailDeliveryError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Nie udało się wysłać wiadomości z linkiem potwierdzającym. Spróbuj ponownie za chwilę.",
            ) from exc

        return ResendVerificationResponse(
            message="Nowy link potwierdzający został wysłany na Twój adres e-mail.",
            sent=True,
            already_verified=False,
            cooldown_seconds=settings.email_verification_resend_cooldown_seconds,
        )

    neutral_message = (
        "Jeśli podany adres e-mail istnieje w systemie i wymaga potwierdzenia, "
        "wysłaliśmy nową wiadomość z linkiem aktywacyjnym."
    )
    if payload is None or payload.email is None:
        raise HTTPException(
            status_code=422,
            detail="Podaj adres e-mail lub zaloguj się na swoje konto.",
        )

    normalized_email = payload.email.lower().strip()
    enforce_rate_limit(
        key=f"resend-verify:email:{normalized_email}",
        max_attempts=3,
        window_seconds=900,
        detail="Osiągnięto limit żądań dla tego adresu e-mail.",
    )

    target_user = db.scalar(select(User).where(User.email == normalized_email))
    if target_user is not None and not target_user.email_verified and settings.smtp_configured:
        latest_active = db.scalar(
            select(EmailVerificationToken)
            .where(
                EmailVerificationToken.user_id == target_user.id,
                EmailVerificationToken.used_at.is_(None),
                EmailVerificationToken.revoked_at.is_(None),
            )
            .order_by(EmailVerificationToken.created_at.desc())
        )
        now = utc_now()
        can_send = True
        if latest_active is not None:
            created_at = ensure_utc_naive(latest_active.created_at)
            if created_at is not None:
                elapsed = (now - created_at).total_seconds()
                if elapsed < settings.email_verification_resend_cooldown_seconds:
                    can_send = False
        if can_send:
            try:
                _issue_verification_token_and_send(db, target_user)
            except (EmailNotConfiguredError, EmailDeliveryError):
                logger.warning("Unauthenticated resend verification failed for user_id=%s", target_user.id)

    return ResendVerificationResponse(
        message=neutral_message,
        sent=True,
        already_verified=False,
        cooldown_seconds=settings.email_verification_resend_cooldown_seconds,
    )