"""The sign-in email: its content, the send, and the removal of our copy from Sent, with
fake SMTP and IMAP servers (no network)."""

import json

import pytest

from legal_chat import mailer
from legal_chat.mailer import GmailSender, compose, message

SENDER = "portfolio@example.com"
LINK = "https://chat.example.com/#entrar=abc.def"


def test_the_email_has_the_code_and_the_link_in_text_and_html():
    for lang in ("pt", "en", "fr"):
        subject, text, html = compose("042137", LINK, lang)
        assert subject
        for body in (text, html):
            assert "042137" in body and LINK in body
            assert "7 dias" in body or "7 days" in body
        assert "$" not in html  # every placeholder filled
    assert compose("1", LINK, "fr")[0] == compose("1", LINK, "pt")[0]


def test_the_email_is_in_both_languages_the_page_s_first():
    for lang, first, second in (("pt", "Olá!", "Hello!"), ("en", "Hello!", "Olá!")):
        subject, text, html = compose("042137", LINK, lang)
        assert "chat jurídico" in subject and "consumer law chat" in subject
        for body in (text, html):
            assert body.index(first) < body.index(second)
            assert "7 dias" in body and "7 days" in body
            assert "Apagar meus dados" in body and "Delete my data" in body
        assert text.count("042137") == 1 and html.count("042137") == 1


def test_the_link_is_escaped_in_the_html():
    _, _, html = compose("000000", 'https://x.example/#a"><script>', "pt")
    assert "<script>" not in html and "&quot;&gt;&lt;script&gt;" in html


def test_the_message_has_both_parts_and_its_own_message_id():
    mail = message(SENDER, "ana@example.com", "123456", LINK, "en")
    assert mail["To"] == "ana@example.com"
    assert mail["Message-ID"].endswith("@example.com>")
    assert mail["Auto-Submitted"] == "auto-generated"
    assert [part.get_content_type() for part in mail.iter_parts()] == ["text/plain", "text/html"]


class FakeSMTP:
    sent: list = []

    def __init__(self, host, port, timeout):
        assert (host, port) == (mailer.SMTP_HOST, mailer.SMTP_PORT)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context):
        self.tls = True

    def login(self, user, password):
        assert self.tls and (user, password) == (SENDER, "app-password")

    def send_message(self, mail):
        FakeSMTP.sent.append(mail)


class FakeIMAP:
    """Gmail's special-use folders, in Portuguese, and a Sent that holds the sent copy."""

    def __init__(self, sent_ids, fail=False):
        self.boxes = {'"[Gmail]/E-mails enviados"': list(sent_ids), '"[Gmail]/Lixeira"': []}
        self.selected, self.deleted, self.expunged, self.fail = None, [], [], fail

    def __call__(self, host, ssl_context, timeout):
        if self.fail:
            raise OSError("unreachable")
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        pass

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"',
                      b'(\\HasNoChildren \\Sent) "/" "[Gmail]/E-mails enviados"',
                      b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Lixeira"']  # fmt: skip

    def select(self, box):
        self.selected = box

    def uid(self, command, *args):
        box = self.boxes[self.selected]
        if command == "SEARCH":
            wanted = args[-1].strip('"')
            return "OK", [" ".join(str(i) for i, mid in enumerate(box) if mid == wanted).encode()]
        if command == "MOVE":
            moved = box[int(args[0])]
            box[int(args[0])] = None
            self.boxes[args[1]].append(moved)
        if command == "STORE":
            self.deleted.append((self.selected, int(args[0])))
        return "OK", [b""]

    def expunge(self):
        self.expunged.append(self.selected)

    def close(self):
        self.selected = None


@pytest.fixture
def fake_smtp(monkeypatch):
    FakeSMTP.sent = []
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(mailer.time, "sleep", lambda s: None)


def test_send_then_remove_the_copy_from_sent(fake_smtp, monkeypatch, capsys):
    loads = []
    sender = GmailSender(SENDER, lambda: loads.append(1) or "app-password")
    imap = FakeIMAP([])
    monkeypatch.setattr(mailer.imaplib, "IMAP4_SSL", imap)
    original = mailer.message

    def keep_copy(*args):
        mail = original(*args)
        imap.boxes['"[Gmail]/E-mails enviados"'].append(mail["Message-ID"])
        return mail

    monkeypatch.setattr(mailer, "message", keep_copy)
    sender.send("ana@example.com", "123456", LINK, "pt")
    sender.send("bia@example.com", "654321", LINK, "pt")
    assert [m["To"] for m in FakeSMTP.sent] == ["ana@example.com", "bia@example.com"]
    assert imap.boxes['"[Gmail]/E-mails enviados"'] == [None, None]  # moved out of Sent
    assert imap.expunged == ['"[Gmail]/Lixeira"'] * 2 and len(imap.deleted) == 2
    assert loads == [1]  # the password is read from SSM once per instance
    assert capsys.readouterr().out == ""


def test_a_copy_that_cannot_be_removed_is_logged_without_the_address(fake_smtp, monkeypatch,
                                                                     capsys):  # fmt: skip
    sender = GmailSender(SENDER, lambda: "app-password")
    monkeypatch.setattr(mailer.imaplib, "IMAP4_SSL", FakeIMAP([], fail=True))
    sender.send("ana@example.com", "123456", LINK, "pt")
    assert len(FakeSMTP.sent) == 1  # sent all the same
    out = capsys.readouterr().out
    assert [json.loads(line)["event"] for line in out.splitlines()] == [
        "sent-copy-error", "sent-copy-kept"]  # fmt: skip
    assert "ana@" not in out

    monkeypatch.setattr(mailer.imaplib, "IMAP4_SSL", FakeIMAP([]))  # never shows up in Sent
    sender.send("ana@example.com", "123456", LINK, "pt")
    out = capsys.readouterr().out
    assert json.loads(out)["event"] == "sent-copy-kept" and "ana@" not in out
