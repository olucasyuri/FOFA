"""IMAP/SMTP e-mail integration tools (all blocking I/O executed via asyncio.to_thread)."""

from __future__ import annotations

import asyncio
import email
import imaplib
import re
import smtplib
from email.header import decode_header
from email.message import EmailMessage, Message
from html import unescape
from typing import Any

from app.config import Settings

SOCKET_TIMEOUT = 15.0
MAX_BODY_CHARS = 6000


def _not_configured_error() -> dict[str, Any]:
    return {
        "error": "E-mail não configurado.",
        "hint": "Defina EMAIL_ADDRESS, EMAIL_PASSWORD (ex.: Senha de App) e EMAIL_IMAP_HOST no .env.",
    }


def _decode_mime(raw_value: str | None) -> str:
    if not raw_value:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(raw_value):
        if isinstance(chunk, bytes):
            enc = charset or "utf-8"
            try:
                parts.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts).strip()


def _strip_html(html_text: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?(</\1>)", " ", html_text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_text_body(msg: Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disposition:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
            if content_type == "text/plain":
                plain_parts.append(decoded)
            elif content_type == "text/html":
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
            if msg.get_content_type() == "text/html":
                html_parts.append(decoded)
            else:
                plain_parts.append(decoded)

    if plain_parts:
        return "\n".join(plain_parts).strip()
    if html_parts:
        return _strip_html("\n".join(html_parts))
    return ""


def _imap_fetch_summaries(
    settings: Settings,
    folder: str,
    criteria: str,
    limit: int,
) -> dict[str, Any]:
    with imaplib.IMAP4_SSL(
        settings.email_imap_host,
        settings.email_imap_port,
        timeout=SOCKET_TIMEOUT,
    ) as imap:
        imap.login(settings.email_address, settings.email_password)
        status, _ = imap.select(folder, readonly=True)
        if status != "OK":
            return {"error": f"Não foi possível abrir a pasta IMAP '{folder}'."}

        status, data = imap.uid("search", None, criteria)
        if status != "OK" or not data or not data[0]:
            return {"folder": folder, "count": 0, "messages": []}

        uids = data[0].split()
        selected_uids = list(reversed(uids[-limit:]))

        messages: list[dict[str, Any]] = []
        for uid_bytes in selected_uids:
            uid_str = uid_bytes.decode("ascii", errors="ignore")
            f_status, msg_data = imap.uid("fetch", uid_bytes, "(BODY.PEEK[])")
            if f_status != "OK" or not msg_data:
                continue
            raw_bytes = None
            for part in msg_data:
                if isinstance(part, tuple) and len(part) >= 2:
                    raw_bytes = part[1]
                    break
            if not raw_bytes:
                continue
            msg = email.message_from_bytes(raw_bytes)
            body = _extract_text_body(msg)
            preview = re.sub(r"\s+", " ", body)[:220]
            messages.append(
                {
                    "uid": uid_str,
                    "subject": _decode_mime(msg.get("Subject")) or "(sem assunto)",
                    "from": _decode_mime(msg.get("From")),
                    "date": _decode_mime(msg.get("Date")),
                    "preview": preview,
                }
            )
        return {"folder": folder, "count": len(messages), "messages": messages}


def _imap_read_one(settings: Settings, uid: str, folder: str) -> dict[str, Any]:
    with imaplib.IMAP4_SSL(
        settings.email_imap_host,
        settings.email_imap_port,
        timeout=SOCKET_TIMEOUT,
    ) as imap:
        imap.login(settings.email_address, settings.email_password)
        status, _ = imap.select(folder, readonly=True)
        if status != "OK":
            return {"error": f"Não foi possível abrir a pasta IMAP '{folder}'."}

        f_status, msg_data = imap.uid("fetch", uid.encode("ascii"), "(BODY.PEEK[])")
        if f_status != "OK" or not msg_data:
            return {"error": f"E-mail UID {uid} não encontrado."}

        raw_bytes = None
        for part in msg_data:
            if isinstance(part, tuple) and len(part) >= 2:
                raw_bytes = part[1]
                break
        if not raw_bytes:
            return {"error": f"Conteúdo vazio para UID {uid}."}

        msg = email.message_from_bytes(raw_bytes)
        body = _extract_text_body(msg)
        truncated = len(body) > MAX_BODY_CHARS
        return {
            "uid": uid,
            "folder": folder,
            "subject": _decode_mime(msg.get("Subject")) or "(sem assunto)",
            "from": _decode_mime(msg.get("From")),
            "to": _decode_mime(msg.get("To")),
            "date": _decode_mime(msg.get("Date")),
            "body": body[:MAX_BODY_CHARS],
            "truncated": truncated,
        }


def _smtp_send_sync(settings: Settings, to: str, subject: str, body: str) -> dict[str, Any]:
    msg = EmailMessage()
    msg["From"] = settings.email_address
    msg["To"] = to.strip()
    msg["Subject"] = subject.strip()
    msg.set_content(body or "")

    if settings.email_smtp_port == 587:
        with smtplib.SMTP(
            settings.email_smtp_host,
            settings.email_smtp_port,
            timeout=SOCKET_TIMEOUT,
        ) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.login(settings.email_address, settings.email_password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP_SSL(
            settings.email_smtp_host,
            settings.email_smtp_port,
            timeout=SOCKET_TIMEOUT,
        ) as smtp:
            smtp.login(settings.email_address, settings.email_password)
            smtp.send_message(msg)

    return {"sent": True, "to": msg["To"], "subject": msg["Subject"]}


async def email_list_recent(
    settings: Settings,
    limit: int = 8,
    unread_only: bool = False,
    folder: str = "INBOX",
) -> dict[str, Any]:
    if not settings.email_configured:
        return _not_configured_error()

    cap = max(1, min(int(limit or 8), 20))
    criteria = "UNSEEN" if unread_only else "ALL"
    try:
        return await asyncio.to_thread(_imap_fetch_summaries, settings, folder, criteria, cap)
    except Exception as exc:
        return {"error": f"Falha IMAP ao listar e-mails: {exc}"}


async def email_search(
    settings: Settings,
    query: str,
    limit: int = 8,
    folder: str = "INBOX",
) -> dict[str, Any]:
    if not settings.email_configured:
        return _not_configured_error()

    clean_query = (query or "").replace('"', "").replace("\r", "").replace("\n", "").strip()
    if not clean_query:
        return {"error": "Informe um termo de busca para pesquisar e-mails."}

    cap = max(1, min(int(limit or 8), 20))
    criteria = f'(OR (OR SUBJECT "{clean_query}" FROM "{clean_query}") TEXT "{clean_query}")'
    try:
        return await asyncio.to_thread(_imap_fetch_summaries, settings, folder, criteria, cap)
    except Exception as exc:
        return {"error": f"Falha IMAP ao buscar e-mails: {exc}"}


async def email_read_message(
    settings: Settings,
    uid: str,
    folder: str = "INBOX",
) -> dict[str, Any]:
    if not settings.email_configured:
        return _not_configured_error()

    clean_uid = (uid or "").strip()
    if not clean_uid:
        return {"error": "Informe o UID do e-mail."}
    try:
        return await asyncio.to_thread(_imap_read_one, settings, clean_uid, folder)
    except Exception as exc:
        return {"error": f"Falha IMAP ao ler e-mail: {exc}"}


async def email_send(
    settings: Settings,
    to: str,
    subject: str,
    body: str,
) -> dict[str, Any]:
    if not settings.email_configured:
        return _not_configured_error()

    if not (to or "").strip() or not (subject or "").strip():
        return {"error": "Campos 'to' e 'subject' são obrigatórios."}
    try:
        return await asyncio.to_thread(_smtp_send_sync, settings, to, subject, body)
    except Exception as exc:
        return {"error": f"Falha SMTP ao enviar e-mail: {exc}"}
