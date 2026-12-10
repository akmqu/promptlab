from __future__ import annotations

from email.message import EmailMessage
from email.utils import formataddr
import html
import logging
import smtplib
import ssl

from app.config import get_settings

logger = logging.getLogger(__name__)


class EmailNotConfiguredError(Exception):
    pass


class EmailDeliveryError(Exception):
    pass


def build_verification_url(raw_token: str) -> str:
    settings = get_settings()
    base_url = settings.normalized_app_base_url
    return f"{base_url}/verify-email#token={raw_token}"


def build_password_reset_url(raw_token: str) -> str:
    settings = get_settings()
    base_url = settings.normalized_app_base_url
    return f"{base_url}/reset-password#token={raw_token}"


def _send_email_message(message: EmailMessage) -> None:
    settings = get_settings()
    if not settings.smtp_configured:
        raise EmailNotConfiguredError("Wysyłka wiadomości e-mail jest obecnie niedostępna.")

    tls_context = ssl.create_default_context()
    try:
        if settings.smtp_use_ssl:
            with smtplib.SMTP_SSL(
                host=settings.smtp_host.strip(),
                port=settings.smtp_port,
                timeout=settings.smtp_timeout_seconds,
                context=tls_context,
            ) as server:
                if settings.smtp_user.strip():
                    server.login(settings.smtp_user.strip(), settings.smtp_password)
                server.send_message(message)
        else:
            with smtplib.SMTP(
                host=settings.smtp_host.strip(),
                port=settings.smtp_port,
                timeout=settings.smtp_timeout_seconds,
            ) as server:
                server.ehlo()
                if settings.smtp_use_tls:
                    server.starttls(context=tls_context)
                    server.ehlo()
                if settings.smtp_user.strip():
                    server.login(settings.smtp_user.strip(), settings.smtp_password)
                server.send_message(message)
    except (smtplib.SMTPException, OSError, TimeoutError) as exc:
        logger.warning("SMTP delivery failed: error_type=%s", type(exc).__name__)
        raise EmailDeliveryError(
            "Nie udało się wysłać wiadomości e-mail. Spróbuj ponownie za chwilę."
        ) from exc


def send_verification_email(
    *,
    recipient_email: str,
    display_name: str,
    raw_token: str,
    expires_hours: int = 24,
) -> None:
    settings = get_settings()
    if not settings.smtp_configured:
        raise EmailNotConfiguredError("Wysyłka wiadomości e-mail jest obecnie niedostępna.")

    verification_url = build_verification_url(raw_token)
    safe_name = (display_name or "Użytkowniku").strip()
    escaped_name = html.escape(safe_name)
    escaped_url = html.escape(verification_url, quote=True)
    escaped_token = html.escape(raw_token)

    subject = "PromptLab — Potwierdź swój adres e-mail"
    plain_body = (
        f"Cześć {safe_name},\n\n"
        "Otrzymaliśmy prośbę o potwierdzenie Twojego adresu e-mail w aplikacji PromptLab.\n"
        "Aby dokończyć weryfikację, otwórz poniższy jednorazowy link:\n\n"
        f"{verification_url}\n\n"
        "Możesz także wpisać poniższy jednorazowy kod weryfikacyjny bezpośrednio na stronie weryfikacji:\n"
        f"{raw_token}\n\n"
        f"Ważność linku i kodu: {expires_hours} godz. Mogą zostać użyte tylko raz.\n\n"
        "Jeśli nie zakładałeś(-aś) konta w PromptLab ani nie prosiłeś(-aś) o tę wiadomość, "
        "zignoruj ją — Twój adres nie zostanie potwierdzony bez otwarcia linku i zatwierdzenia operacji.\n\n"
        "Pozdrawiamy,\n"
        "Zespół PromptLab"
    )

    html_body = f"""<!DOCTYPE html>
<html lang="pl">
<head>
  <meta charset="utf-8" />
  <title>{html.escape(subject)}</title>
</head>
<body style="margin:0;padding:24px;background:#f3f5f7;font-family:'Segoe UI',Arial,sans-serif;color:#202733;">
  <div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #d5dbe3;border-radius:8px;padding:28px;">
    <div style="font-size:18px;font-weight:700;color:#17202b;margin-bottom:16px;">
      Prompt<span style="color:#315d8c;">Lab</span>
    </div>
    <h1 style="font-size:20px;margin:0 0 12px;color:#17202b;">Potwierdź swój adres e-mail</h1>
    <p style="margin:0 0 14px;line-height:1.55;color:#394456;">
      Cześć <strong>{escaped_name}</strong>,
    </p>
    <p style="margin:0 0 18px;line-height:1.55;color:#394456;">
      Kliknij poniższy przycisk, aby potwierdzić swój adres e-mail powiązany z kontem PromptLab.
    </p>
    <p style="margin:0 0 20px;">
      <a href="{escaped_url}"
         style="display:inline-block;background:#315d8c;color:#ffffff;text-decoration:none;font-weight:600;padding:11px 18px;border-radius:6px;">
        Potwierdź adres e-mail
      </a>
    </p>
    <p style="margin:0 0 6px;font-size:12px;color:#5f6b7b;">
      Jednorazowy kod weryfikacyjny (do ręcznego wklejenia):
    </p>
    <div style="background:#f8f9fb;border:1px solid #d5dbe3;border-radius:6px;padding:10px 12px;font-family:monospace;font-size:13px;word-break:break-all;color:#17202b;margin-bottom:16px;">
      {escaped_token}
    </div>
    <p style="margin:0 0 8px;font-size:12px;color:#5f6b7b;">
      Jeśli przycisk nie działa, skopiuj i wklej poniższy adres do przeglądarki:
    </p>
    <p style="margin:0 0 18px;font-size:12px;word-break:break-all;color:#315d8c;">
      {escaped_url}
    </p>
    <div style="background:#eef3f7;border:1px solid #cbd6e1;border-radius:6px;padding:12px 14px;font-size:12px;color:#344253;margin-bottom:16px;">
      <strong>Ważność linku i kodu:</strong> {expires_hours} godz. Służą wyłącznie do jednorazowego użycia.
    </div>
    <p style="margin:0;font-size:12px;line-height:1.5;color:#5f6b7b;">
      Jeśli nie zakładałeś(-aś) konta w PromptLab ani nie prosiłeś(-aś) o tę wiadomość,
      po prostu ją zignoruj — żadne zmiany nie zostaną wprowadzone na koncie.
    </p>
  </div>
</body>
</html>"""

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = formataddr((settings.smtp_from_name, settings.smtp_from_email.strip()))
    message["To"] = recipient_email
    message.set_content(plain_body)
    message.add_alternative(html_body, subtype="html")

    _send_email_message(message)


def send_password_reset_email(
    *,
    recipient_email: str,
    display_name: str,
    raw_token: str,
    expires_minutes: int = 60,
) -> None:
    settings = get_settings()
    if not settings.smtp_configured:
        raise EmailNotConfiguredError("Wysyłka wiadomości e-mail jest obecnie niedostępna.")

    reset_url = build_password_reset_url(raw_token)
    safe_name = (display_name or "Użytkowniku").strip()
    escaped_name = html.escape(safe_name)
    escaped_url = html.escape(reset_url, quote=True)
    escaped_token = html.escape(raw_token)

    subject = "PromptLab — Resetowanie hasła do konta"
    plain_body = (
        f"Cześć {safe_name},\n\n"
        "Otrzymaliśmy prośbę o zresetowanie hasła do Twojego konta w aplikacji PromptLab.\n"
        "Aby ustawić nowe hasło, otwórz poniższy jednorazowy link:\n\n"
        f"{reset_url}\n\n"
        "Możesz również wpisać poniższy jednorazowy kod resetowania na stronie ustawiania nowego hasła:\n"
        f"{raw_token}\n\n"
        f"Ważność linku i kodu: {expires_minutes} min (1 godzina). Po użyciu wygasają automatycznie, "
        "a wszystkie wcześniejsze aktywne sesje zostaną wylogowane.\n\n"
        "Jeśli to nie Ty prosiłeś(-aś) o zmianę hasła, zignoruj tę wiadomość — Twoje obecne hasło pozostanie bez zmian.\n\n"
        "Pozdrawiamy,\n"
        "Zespół PromptLab"
    )

    html_body = f"""<!DOCTYPE html>
<html lang="pl">
<head>
  <meta charset="utf-8" />
  <title>{html.escape(subject)}</title>
</head>
<body style="margin:0;padding:24px;background:#f3f5f7;font-family:'Segoe UI',Arial,sans-serif;color:#202733;">
  <div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #d5dbe3;border-radius:8px;padding:28px;">
    <div style="font-size:18px;font-weight:700;color:#17202b;margin-bottom:16px;">
      Prompt<span style="color:#315d8c;">Lab</span>
    </div>
    <h1 style="font-size:20px;margin:0 0 12px;color:#17202b;">Ustaw nowe hasło</h1>
    <p style="margin:0 0 14px;line-height:1.55;color:#394456;">
      Cześć <strong>{escaped_name}</strong>,
    </p>
    <p style="margin:0 0 18px;line-height:1.55;color:#394456;">
      Otrzymaliśmy prośbę o zresetowanie hasła do Twojego konta PromptLab.
      Kliknij poniższy przycisk, aby ustawić nowe hasło:
    </p>
    <p style="margin:0 0 20px;">
      <a href="{escaped_url}"
         style="display:inline-block;background:#315d8c;color:#ffffff;text-decoration:none;font-weight:600;padding:11px 18px;border-radius:6px;">
        Ustaw nowe hasło
      </a>
    </p>
    <p style="margin:0 0 6px;font-size:12px;color:#5f6b7b;">
      Jednorazowy kod resetowania hasła:
    </p>
    <div style="background:#f8f9fb;border:1px solid #d5dbe3;border-radius:6px;padding:10px 12px;font-family:monospace;font-size:13px;word-break:break-all;color:#17202b;margin-bottom:16px;">
      {escaped_token}
    </div>
    <p style="margin:0 0 8px;font-size:12px;color:#5f6b7b;">
      Jeśli przycisk nie działa, skopiuj i wklej poniższy adres do przeglądarki:
    </p>
    <p style="margin:0 0 18px;font-size:12px;word-break:break-all;color:#315d8c;">
      {escaped_url}
    </p>
    <div style="background:#eef3f7;border:1px solid #cbd6e1;border-radius:6px;padding:12px 14px;font-size:12px;color:#344253;margin-bottom:16px;">
      <strong>Ważność linku i kodu:</strong> {expires_minutes} min. Link i kod są jednorazowe.
    </div>
    <p style="margin:0;font-size:12px;line-height:1.5;color:#5f6b7b;">
      Jeśli nie prosiłeś(-aś) o zresetowanie hasła, po prostu zignoruj tę wiadomość —
      Twoje obecne hasło pozostanie niezmienione.
    </p>
  </div>
</body>
</html>"""

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = formataddr((settings.smtp_from_name, settings.smtp_from_email.strip()))
    message["To"] = recipient_email
    message.set_content(plain_body)
    message.add_alternative(html_body, subtype="html")

    _send_email_message(message)