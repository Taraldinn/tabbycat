# Client Portal Password Reset Design

**Date:** 2026-12-01
**Scope:** `saas_client` (e.g., `client.mimentbd.com`) and `saas.emails`

## Intent
Allow client portal users who forget their password (or username) to request a password reset email from the sign-in page and set a new password via a secure, time-limited, single-use link.

## Approaches Considered
1. **Subclass Django's built-in `PasswordReset*View` and `PasswordResetForm` in `saas_client`, overriding `send_mail` to dispatch via `saas.emails._send_saas_email` (Chosen):** Reuses Django's `default_token_generator`, `urlsafe_base64_encode`/`decode`, user-enumeration protection, and password validators while matching `saas_client`'s UI, URL namespace (`saas_client`), and Bengal Tab's non-blocking SMTP delivery.
2. **Use Tabbycat's default `django.contrib.auth` registration templates:** Rejected because they use tournament-scoped templates (`templates/registration/*.html`), send SMTP synchronously on the request thread, and do not match the `saas_client` portal branding or URL namespace.
3. **Custom token model and views:** Rejected as unnecessary duplication of Django's built-in token and password validation machinery.

## Design
- **Login page (`tabbycat/saas_client/templates/saas_client/login.html`):** Add a "Forgot password?" link to `saas_client:password_reset`.
- **Routes (`tabbycat/saas_client/urls.py`):**
  - `password-reset/` (`password_reset`)
  - `password-reset/done/` (`password_reset_done`)
  - `reset/<uidb64>/<token>/` (`password_reset_confirm`)
  - `reset/done/` (`password_reset_complete`)
- **Email (`tabbycat/saas/emails.py` & `tabbycat/saas/templates/saas/emails/client_password_reset.html`):**
  - `send_client_password_reset_email(user, reset_url, request=None)` renders `saas/emails/client_password_reset.html` (extending `saas/emails/base.html`) with the account's username and reset CTA URL, and sends it via `_send_saas_email`.
- **Views & Forms (`tabbycat/saas_client/views.py`, `tabbycat/saas_client/forms.py`):**
  - `ClientPasswordResetForm(PasswordResetForm)` overrides `send_mail` to build the `saas_client:password_reset_confirm` URL for the current request's host/protocol and call `send_client_password_reset_email`.
  - Subclasses of `PasswordResetView`, `PasswordResetDoneView`, `PasswordResetConfirmView`, and `PasswordResetCompleteView` wired to `saas_client` templates and `reverse_lazy` success URLs.
- **Verification:** Tests in `tabbycat/saas/tests.py` covering the login link, reset request for existing and non-existing emails, email content/URL, valid token password update + login, and invalid/reused token rejection.
