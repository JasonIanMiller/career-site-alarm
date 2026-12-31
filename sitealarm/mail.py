"""Put the alarm's own notice in your inbox, and nothing else.

The only mail commands here are login, append, and logout. Nothing reads, moves,
flags, or deletes mail, and nothing sends it. The password is read from Windows
Credential Manager when it's needed and is never kept, logged, or shown.
"""

from __future__ import annotations

import ctypes
import datetime as dt
import imaplib
import ssl
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime, formataddr, make_msgid

from .clock import to_local
from .text import clean

SENDER = "Career Site Alarm"


class MailError(RuntimeError):
    pass


@dataclass(frozen=True)
class MailSettings:
    """The [mail] table of the config. The password isn't here: only its name in
    Credential Manager is."""
    address: str
    server: str
    credential: str
    port: int = 993


def build_message(subject: str, body: str, now: dt.datetime, address: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = formataddr((SENDER, address))
    message["To"] = address
    message["Date"] = format_datetime(to_local(now))
    message["Message-ID"] = make_msgid(idstring="sitealarm", domain=address.split("@")[1])
    message["Subject"] = clean(subject, 200)
    message.set_content(body, subtype="plain", charset="utf-8")
    return message


def read_password(credential: str) -> str:
    """The stored password. Read only: this can't add, change, or delete a credential."""
    from ctypes import wintypes

    class _Credential(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                 ctypes.POINTER(ctypes.POINTER(_Credential))]
    advapi.CredReadW.restype = wintypes.BOOL
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    advapi.CredFree.restype = None
    found = ctypes.POINTER(_Credential)()
    if not advapi.CredReadW(credential, 1, 0, ctypes.byref(found)):
        raise MailError(f"Credential Manager entry '{credential}' can't be read "
                        f"(Windows error {ctypes.get_last_error()})")
    try:
        blob = ctypes.string_at(found.contents.CredentialBlob, found.contents.CredentialBlobSize)
    finally:
        advapi.CredFree(found)
    try:
        return blob.decode("utf-16-le")
    except UnicodeDecodeError:
        raise MailError(f"Credential Manager entry '{credential}' isn't text") from None


class Inbox:
    def __init__(self, settings: MailSettings, *, password=read_password, connect=imaplib.IMAP4_SSL):
        self._settings, self._password, self._connect = settings, password, connect

    def deliver(self, message: EmailMessage) -> None:
        """One append, unread. Returns only if the mailbox accepted it."""
        secret, settings = "", self._settings
        try:
            secret = self._password(settings.credential)
            client = self._connect(settings.server, settings.port,
                                   ssl_context=ssl.create_default_context(), timeout=60)
            try:
                client.login(settings.address, secret)
                status, _ = client.append("INBOX", None, imaplib.Time2Internaldate(time.time()),
                                          message.as_bytes(policy=SMTP))
            finally:
                try:
                    client.logout()
                except Exception:         # the append's own result is what matters
                    pass
        except MailError:
            raise
        except Exception as exc:
            reason = str(exc).replace(secret, "***") if secret else str(exc)
            raise MailError(clean(f"{type(exc).__name__}: {reason}", 200)) from None
        if status != "OK":
            raise MailError(f"the mailbox answered {clean(status, 40)}")
