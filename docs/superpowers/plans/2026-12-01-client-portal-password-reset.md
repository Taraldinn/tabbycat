# Client Portal Password Reset Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a complete forgot-password and password-reset flow to the `saas_client` portal (`client.mimentbd.com`).

**Architecture:** Subclass Django's `PasswordResetForm` and `PasswordReset*View` classes inside `saas_client`, overriding `send_mail` to dispatch a Bengal Tab–branded email asynchronously via `saas.emails._send_saas_email`. All UI pages extend `saas_client/base.html`.

**Tech Stack:** Django Auth (`PasswordResetForm`, `PasswordReset*View`), `saas.emails`, Django Templates, `TestCase` via `docker compose exec -T web python tabbycat/manage.py test`.

**Spec:** `docs/superpowers/specs/2026-12-01-client-portal-password-reset-design.md`

## Global Constraints
- Must preserve `saas_client` namespace (`saas_client:password_reset`, `saas_client:password_reset_done`, `saas_client:password_reset_confirm`, `saas_client:password_reset_complete`).
- Must use `_send_saas_email` and `saas/emails/base.html` for Bengal Tab branding and non-blocking SMTP delivery.
- Must not leak whether an email address is registered on `password-reset/done/`.

## Review Focus
- Unknown email submitted on `/password-reset/`: still redirects to `/password-reset/done/` without sending email or exposing account existence.
- Invalid or expired `<uidb64>/<token>` on `/reset/<uidb64>/<token>/`: renders the invalid-link state cleanly without a 500 error.
- Token reuse after successful reset: token is invalidated once the password is changed.
- Multi-host URL generation: reset link uses the incoming request's host (e.g., `client.mimentbd.com`) and scheme.
- Inactive user (`is_active=False`): does not receive a reset email.

---

### Task 1: Add `send_client_password_reset_email` and email template

**Files:**
- Modify: `tabbycat/saas/emails.py`
- Create: `tabbycat/saas/templates/saas/emails/client_password_reset.html`
- Test: `tabbycat/saas/tests.py`

**Interfaces:**
- Produces: `send_client_password_reset_email(user, reset_url: str, request=None) -> int` in `saas.emails`

- [ ] **Step 1: Write the failing test**
  Add a test in `tabbycat/saas/tests.py` calling `send_client_password_reset_email(user, reset_url='https://client.example.com/reset/abc/tok/')` and asserting `mail.outbox` receives 1 email containing the username and reset URL.

- [ ] **Step 2: Run test to verify it fails**
  Run: `docker compose exec -T web python tabbycat/manage.py test saas.tests.SaaSTransactionalEmailsTestCase --keepdb`
  Expected: FAIL with `ImportError` for `send_client_password_reset_email`.

- [ ] **Step 3: Implement `send_client_password_reset_email` and `client_password_reset.html`**
  Create `tabbycat/saas/templates/saas/emails/client_password_reset.html` extending `saas/emails/base.html`, and add `send_client_password_reset_email` to `tabbycat/saas/emails.py`.

- [ ] **Step 4: Run test to verify it passes**
  Run: `docker compose exec -T web python tabbycat/manage.py test saas.tests.SaaSTransactionalEmailsTestCase --keepdb`
  Expected: PASS.

---

### Task 2: Add `ClientPasswordResetForm`, views, URLs, and portal templates

**Files:**
- Modify: `tabbycat/saas_client/forms.py`
- Modify: `tabbycat/saas_client/views.py`
- Modify: `tabbycat/saas_client/urls.py`
- Modify: `tabbycat/saas_client/templates/saas_client/login.html`
- Create: `tabbycat/saas_client/templates/saas_client/password_reset_form.html`
- Create: `tabbycat/saas_client/templates/saas_client/password_reset_done.html`
- Create: `tabbycat/saas_client/templates/saas_client/password_reset_confirm.html`
- Create: `tabbycat/saas_client/templates/saas_client/password_reset_complete.html`
- Test: `tabbycat/saas/tests.py`

**Interfaces:**
- Consumes: `send_client_password_reset_email` from `saas.emails`
- Produces: `saas_client:password_reset`, `saas_client:password_reset_done`, `saas_client:password_reset_confirm`, `saas_client:password_reset_complete`

- [ ] **Step 1: Write failing integration tests**
  Add tests in `tabbycat/saas/tests.py` covering:
  - `GET /login/` on `HTTP_HOST='client.example.com'` includes the `/password-reset/` link.
  - `POST /password-reset/` with valid email redirects to `/password-reset/done/` and sends email with `https://client.example.com/reset/...` (or `http://client.example.com/reset/...`).
  - `POST /password-reset/` with unknown email redirects to `/password-reset/done/` and sends 0 emails.
  - Completing `/reset/<uidb64>/<token>/` updates the password, redirects to `/reset/done/`, allows login with the new password, and invalidates the token on reuse.
  - `GET /reset/invalid/invalid/` renders the invalid link message with status 200.

- [ ] **Step 2: Run tests to verify they fail**
  Run: `docker compose exec -T web python tabbycat/manage.py test saas.tests.SaaSTenancyClientPortalTestCase --keepdb` (or the relevant test class)
  Expected: FAIL (404 on `/password-reset/`).

- [ ] **Step 3: Implement form, views, URLs, and templates**
  - Add `ClientPasswordResetForm` in `tabbycat/saas_client/forms.py`.
  - Add `ClientPasswordResetView`, `ClientPasswordResetDoneView`, `ClientPasswordResetConfirmView`, `ClientPasswordResetCompleteView` in `tabbycat/saas_client/views.py`.
  - Register the 4 URLs in `tabbycat/saas_client/urls.py`.
  - Add the "Forgot password?" link in `tabbycat/saas_client/templates/saas_client/login.html` and create the 4 reset templates.

- [ ] **Step 4: Run tests to verify they pass**
  Run: `docker compose exec -T web python tabbycat/manage.py test saas.tests --keepdb`
  Expected: All `saas.tests` PASS.
