#!/usr/bin/env python
"""
Quick SMTP test script for Tabbycat SaaS.
Reads credentials directly from .env and dispatches a test email via SSL.
Usage:
    python bin/test_smtp.py [recipient@example.com]
"""
import os
import sys
import ssl
import smtplib
from pathlib import Path
from email.message import EmailMessage

# Load .env file
env_file = Path(__file__).resolve().parent.parent / ".env"
env_vars = {}
if env_file.exists():
    with open(env_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env_vars[k.strip()] = v.strip().strip("'").strip('"')

host = os.environ.get("EMAIL_HOST") or env_vars.get("EMAIL_HOST", "smtp.mx.cloudflare.net")
port = int(os.environ.get("EMAIL_PORT") or env_vars.get("EMAIL_PORT", 465))
user = os.environ.get("EMAIL_HOST_USER") or env_vars.get("EMAIL_HOST_USER", "api_token")
password = os.environ.get("EMAIL_HOST_PASSWORD") or env_vars.get("EMAIL_HOST_PASSWORD", "")
use_ssl = (os.environ.get("EMAIL_USE_SSL") or env_vars.get("EMAIL_USE_SSL", "true")).lower() in ("true", "1", "yes")
use_tls = (os.environ.get("EMAIL_USE_TLS") or env_vars.get("EMAIL_USE_TLS", "false")).lower() in ("true", "1", "yes")
from_email = os.environ.get("DEFAULT_FROM_EMAIL") or env_vars.get("DEFAULT_FROM_EMAIL", "Tabbycat <noreply@mimentbd.com>")

recipient = sys.argv[1] if len(sys.argv) > 1 else "kferdoush617@gmail.com"

print("=" * 60)
print("Tabbycat SaaS — SMTP Verification")
print("=" * 60)
print(f"Host:       {host}:{port}")
print(f"SSL:        {use_ssl}")
print(f"TLS:        {use_tls}")
print(f"User:       {user}")
print(f"From:       {from_email}")
print(f"To:         {recipient}")
print("-" * 60)

if not password:
    print("ERROR: EMAIL_HOST_PASSWORD is missing in .env")
    sys.exit(1)

msg = EmailMessage()
msg["Subject"] = "Tabbycat SaaS — SMTP Verification Test"
msg["From"] = from_email
msg["To"] = recipient
msg.set_content(
    f"Hello!\n\n"
    f"Congratulations! This test email confirms that your Tabbycat SaaS SMTP "
    f"configuration ({host}:{port}) is operational and successfully delivering messages.\n\n"
    f"Configuration Verified:\n"
    f"- SMTP Server: {host}:{port}\n"
    f"- Protocol:    {'SSL (Port 465)' if use_ssl else 'STARTTLS (Port 587)'}\n"
    f"- From:        {from_email}\n"
    f"- To:          {recipient}\n\n"
    f"Regards,\nTabbycat Team"
)

try:
    if use_ssl:
        context = ssl.create_default_context()
        print(f"Connecting to {host}:{port} with SSL...")
        with smtplib.SMTP_SSL(host, port, context=context, timeout=20) as server:
            server.ehlo()
            print("Authenticating...")
            server.login(user, password)
            print(f"Sending email to {recipient}...")
            server.send_message(msg)
    else:
        print(f"Connecting to {host}:{port} with STARTTLS...")
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.ehlo()
            if use_tls:
                context = ssl.create_default_context()
                server.starttls(context=context)
                server.ehlo()
            print("Authenticating...")
            server.login(user, password)
            print(f"Sending email to {recipient}...")
            server.send_message(msg)

    print("=" * 60)
    print(f"SUCCESS: Email successfully delivered to {recipient}!")
    print("=" * 60)
except Exception as e:
    print("=" * 60)
    print(f"FAILED: SMTP error: {e}")
    print("=" * 60)
    sys.exit(1)
