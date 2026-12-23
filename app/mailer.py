"""Account emails over SMTP. The only email sent today is the password reset link.

Any SMTP provider works (docs/RUNNING.md). Without a username and password the
feature is off: the dashboard hides "Forgot password?" and nothing is sent.
"""

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from html import escape

RESET_TEXT = {
    "en": {
        "subject": "Reset your Job Watcher password",
        "intro": "Someone asked to reset the password of your Job Watcher account ({email}).",
        "action": "Choose a new password",
        "expiry": "This link works once and expires in {minutes} minutes.",
        "ignore": "If this wasn't you, ignore this email: your password stays the same.",
    },
    "fr": {
        "subject": "Réinitialisez votre mot de passe Job Watcher",
        "intro": "Une réinitialisation du mot de passe de votre compte Job Watcher ({email}) "
        "a été demandée.",
        "action": "Choisir un nouveau mot de passe",
        "expiry": "Ce lien fonctionne une seule fois et expire dans {minutes} minutes.",
        "ignore": "Si ce n’était pas vous, ignorez cet e-mail : votre mot de passe ne change pas.",
    },
}


def reset_message(sender, email, link, language, minutes):
    text = RESET_TEXT[language]
    intro = text["intro"].format(email=email)
    expiry = text["expiry"].format(minutes=minutes)
    message = EmailMessage()
    message["Subject"] = text["subject"]
    message["From"] = formataddr(("Job Watcher", sender))
    message["To"] = email
    message.set_content(f"{intro}\n\n{text['action']}:\n{link}\n\n{expiry}\n{text['ignore']}\n")
    message.add_alternative(
        f"<p>{escape(intro)}</p>"
        f'<p><a href="{escape(link)}"><b>{escape(text["action"])}</b></a></p>'
        f"<p>{escape(expiry)}<br>{escape(text['ignore'])}</p>",
        subtype="html",
    )
    return message


def send(settings, message, recipient):
    """Blocking; run it in a thread. Always encrypted: implicit TLS on 465, else STARTTLS."""
    context = ssl.create_default_context()
    if settings.smtp_port == 465:
        client = smtplib.SMTP_SSL(settings.smtp_host, 465, timeout=20, context=context)
    else:
        client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
    with client:
        if settings.smtp_port != 465:
            client.starttls(context=context)
        client.login(settings.smtp_username, settings.smtp_password)
        client.send_message(message, to_addrs=[recipient])
