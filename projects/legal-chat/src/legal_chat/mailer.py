"""The sign-in email, sent from the portfolio's Gmail account (ADR-0014, ADR-0022).

- **Send:** SMTP on smtp.gmail.com:587 with STARTTLS, signed in with an app password read
  from SSM at run time (a SecureString; never in an environment variable or a log).
- **Then remove our copy:** Gmail copies every message sent over SMTP to Sent. The copy is
  found by its Message-ID over IMAP, moved to Trash and expunged there, so the visitor's
  address stays in DynamoDB only (7 days) and not in the mailbox. If that fails the email
  still counts as sent, and one log line without the address says the copy was kept.
- **What the email holds:** our text, the code and the link; nothing the visitor typed,
  not even the address in the body, so the form cannot send anyone a message of its own.

The text and HTML follow the layout of the author's other projects' transactional emails
(patterns only, no code): a white card on a warm grey background, a header in capitals,
one button, a footer (`emails/signin.html`).
"""

from __future__ import annotations

import imaplib
import json
import re
import smtplib
import ssl
import time
from collections.abc import Callable
from email.message import EmailMessage
from email.utils import make_msgid
from functools import cached_property
from html import escape
from pathlib import Path
from string import Template

SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 587
IMAP_HOST = "imap.gmail.com"
TIMEOUT_S = 10
FIND_TRIES = 4  # Sent may take a moment to show the message
SPECIAL = re.compile(rb'\((?P<flags>[^)]*)\) "[^"]*" (?P<name>.+)$')

SUBJECT = {
    "pt": "Seu acesso ao chat jurídico do consumidor",
    "en": "Your access to the consumer law chat",
}
TEXT = {
    "pt": {
        "hello": "Olá!",
        "lead": "Use o código abaixo na página do chat, ou clique no botão para entrar.",
        "lead_below": "Use o código acima na página do chat, ou clique no botão para entrar.",
        "code": "Seu código",
        "button": "Entrar no chat",
        "small": "O código e o link valem uma vez, por 15 minutos. Se você não pediu este "
        "e-mail, ignore-o: sem o código ninguém entra.",
        "footer": "Seu e-mail fica guardado até 7 dias depois do último uso, para contar suas "
        "10 perguntas a cada 24 horas e para o autor saber quem testou o portfólio. Para "
        'apagá-lo antes, use "Apagar meus dados" na página ou responda este e-mail.',
    },
    "en": {
        "hello": "Hello!",
        "lead": "Type the code below on the chat page, or click the button to sign in.",
        "lead_below": "Type the code above on the chat page, or click the button to sign in.",
        "code": "Your code",
        "button": "Sign in to the chat",
        "small": "The code and the link work once, for 15 minutes. If you did not ask for "
        "this email, ignore it: no one signs in without the code.",
        "footer": "Your email is kept until 7 days after your last use, to count your 10 "
        "questions every 24 hours and to let the author know who tried the portfolio. To "
        'delete it sooner, use "Delete my data" on the page or reply to this email.',
    },
}
BRAND = "PORTFÓLIO · CHAT JURÍDICO · CONSUMER LAW CHAT"
HTML = Path(__file__).resolve().parent / "emails" / "signin.html"


def compose(code: str, link: str, lang: str) -> tuple[str, str, str]:
    """Subject, text and HTML of the sign-in email, in both languages: the page's first,
    the other below it, so a visitor who asked from the other language still reads it."""
    first = lang if lang in TEXT else "pt"
    second = "en" if first == "pt" else "pt"
    t, o = TEXT[first], TEXT[second]
    subject = f"{SUBJECT[first]} · {SUBJECT[second]}"
    text = (
        f"{t['hello']}\n\n{t['lead']}\n\n{t['code']} / {o['code']}: {code}\n\n"
        f"{t['button']} / {o['button']}: {link}\n\n{t['small']}\n\n"
        f"---\n\n{o['hello']}\n\n{o['lead_below']}\n\n{o['small']}\n\n"
        f"--\n{t['footer']}\n\n{o['footer']}\n"
    )
    values = {key: escape(value) for key, value in t.items()}
    other = {f"other_{key}": escape(value) for key, value in o.items()}
    html = Template(HTML.read_text(encoding="utf-8")).substitute(
        values,
        **other,
        lang="en" if first == "en" else "pt-BR",
        brand=escape(BRAND),
        code_label=f"{values['code']} · {other['other_code']}",
        code=escape(code),
        link=escape(link, quote=True),
        button_label=f"{values['button']} · {other['other_button']}",
    )
    return subject, text, html


def message(sender: str, to: str, code: str, link: str, lang: str) -> EmailMessage:
    subject, text, html = compose(code, link, lang)
    mail = EmailMessage()
    mail["From"] = f"Chat jurídico (portfólio) <{sender}>"
    mail["To"] = to
    mail["Subject"] = subject
    mail["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2])
    mail["Auto-Submitted"] = "auto-generated"
    mail.set_content(text)
    mail.add_alternative(html, subtype="html")
    return mail


def _folders(imap: imaplib.IMAP4) -> dict[str, str]:
    """Special-use folders (RFC 6154) by flag: Gmail's names change with the language."""
    found = {}
    _, lines = imap.list()
    for line in lines or []:
        if isinstance(line, bytes) and (match := SPECIAL.search(line)):
            for flag in (b"\\Sent", b"\\Trash"):
                if flag in match["flags"].split():
                    found[flag.decode()[1:]] = match["name"].decode()
    return found


def _find(imap: imaplib.IMAP4, folder: str, message_id: str) -> list[bytes]:
    imap.select(folder)
    for attempt in range(FIND_TRIES):
        _, data = imap.uid("SEARCH", None, "HEADER", "Message-ID", f'"{message_id}"')
        if uids := (data[0] or b"").split():
            return uids
        time.sleep(0.5 * (attempt + 1))
    return []


class GmailSender:
    def __init__(self, user: str, password: Callable[[], str]) -> None:
        self.user = user
        self._password = password

    @cached_property
    def password(self) -> str:
        return self._password()

    def send(self, to: str, code: str, link: str, lang: str) -> None:
        self.deliver(message(self.user, to, code, link, lang))

    def deliver(self, mail: EmailMessage) -> None:
        """Send one message (it needs a Message-ID), then remove our copy from Sent."""
        context = ssl.create_default_context()
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=TIMEOUT_S) as smtp:
            smtp.starttls(context=context)
            smtp.login(self.user, self.password)
            smtp.send_message(mail)
        try:
            kept = not self.remove_sent_copy(mail["Message-ID"], context)
        except (OSError, imaplib.IMAP4.error) as error:
            kept = True
            print(json.dumps({"event": "sent-copy-error", "type": type(error).__name__}))
        if kept:
            print(json.dumps({"event": "sent-copy-kept"}))

    def remove_sent_copy(self, message_id: str, context: ssl.SSLContext) -> bool:
        """Move our copy from Sent to Trash and expunge it there. True if removed."""
        with imaplib.IMAP4_SSL(IMAP_HOST, ssl_context=context, timeout=TIMEOUT_S) as imap:
            imap.login(self.user, self.password)
            folders = _folders(imap)
            if "Sent" not in folders or "Trash" not in folders:
                return False
            uids = _find(imap, folders["Sent"], message_id)
            if not uids:
                return False
            for uid in uids:
                imap.uid("MOVE", uid, folders["Trash"])
            imap.close()
            uids = _find(imap, folders["Trash"], message_id)
            for uid in uids:
                imap.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
            imap.expunge()
            imap.close()
            return bool(uids)


def ssm_parameter(name: str) -> Callable[[], str]:
    """A loader for a SecureString, read once per instance when first needed."""

    def load() -> str:
        import boto3

        reply = boto3.client("ssm").get_parameter(Name=name, WithDecryption=True)
        return reply["Parameter"]["Value"]

    return load
