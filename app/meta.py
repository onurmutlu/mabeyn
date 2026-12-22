"""WhatsApp Cloud API and Instagram messaging: signatures, webhook parsing, sending,
Instagram comment private replies, profile lookup and token refresh.

Direct-developer mode: the operator connects numbers/accounts they own with
`python -m app.cli channel-add`. Connecting third-party businesses self-serve needs
Meta Tech Provider status and is deliberately not implemented here.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time
from dataclasses import dataclass

import httpx
from cryptography.fernet import Fernet, InvalidToken

WHATSAPP, INSTAGRAM = "whatsapp", "instagram"
KINDS = (WHATSAPP, INSTAGRAM)
WINDOW = 24 * 3600  # free-form replies are only allowed this long after the customer's last message
COMMENT_WINDOW = 7 * 24 * 3600  # one private reply per comment, within this long
LIMITS = {WHATSAPP: 4096, INSTAGRAM: 1000}


class MetaError(Exception):
    pass


@dataclass(frozen=True)
class Inbound:
    kind: str
    account_id: str      # WhatsApp phone_number_id or Instagram user id (our side)
    contact_id: str      # customer wa_id or IGSID
    message_id: str
    text: str            # empty for media
    name: str = ""
    timestamp: float = 0
    echo: bool = False   # sent from the business account itself (Instagram)
    app_id: str = ""


@dataclass(frozen=True)
class Comment:
    """A comment on one of the business's Instagram posts or reels."""
    account_id: str      # our Instagram user id
    comment_id: str
    from_id: str
    username: str
    text: str
    media_id: str = ""
    timestamp: float = 0


def _fernet(secret: str) -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def seal(token: str, secret: str) -> str:
    return _fernet(secret).encrypt(token.encode()).decode()


def unseal(sealed: str, secret: str) -> str:
    try:
        return _fernet(secret).decrypt(sealed.encode()).decode()
    except InvalidToken:
        raise MetaError("Kanal anahtarı çözülemedi (CHANNEL_KEY değişmiş olabilir)") from None


def valid_signature(body: bytes, header: str, secrets: list[str]) -> bool:
    """X-Hub-Signature-256 over the raw body. Instagram may sign with its own app secret."""
    if not header.startswith("sha256="):
        return False
    received = header[7:].encode()
    return any(hmac.compare_digest(hmac.new(s.encode(), body, hashlib.sha256).hexdigest().encode(), received)
               for s in secrets if s)


def parse_webhook(payload: dict) -> list[Inbound]:
    out: list[Inbound] = []
    kind = payload.get("object")
    for entry in payload.get("entry") or []:
        if kind == "whatsapp_business_account":
            for change in entry.get("changes") or []:
                if change.get("field") != "messages":
                    continue
                value = change.get("value") or {}
                number = str((value.get("metadata") or {}).get("phone_number_id", ""))
                names = {c.get("wa_id"): (c.get("profile") or {}).get("name", "") for c in value.get("contacts") or []}
                for m in value.get("messages") or []:
                    if m.get("type") in ("reaction", "system"):
                        continue
                    text = (m.get("text") or {}).get("body", "") if m.get("type") == "text" else ""
                    out.append(Inbound(WHATSAPP, number, str(m.get("from", "")), str(m.get("id", "")), text.strip(),
                                       names.get(m.get("from"), ""), float(m.get("timestamp") or 0)))
        elif kind == "instagram":
            for event in entry.get("messaging") or []:
                m = event.get("message")
                if not m or m.get("is_deleted"):
                    continue
                echo = bool(m.get("is_echo"))
                sender = str((event.get("sender") or {}).get("id", ""))
                recipient = str((event.get("recipient") or {}).get("id", ""))
                stamp = float(event.get("timestamp") or 0)
                out.append(Inbound(INSTAGRAM, str(entry.get("id", "")), recipient if echo else sender,
                                   str(m.get("mid", "")), str(m.get("text") or "").strip(), "",
                                   stamp / 1000 if stamp > 1e11 else stamp, echo, str(m.get("app_id") or "")))
    return [i for i in out if i.account_id and i.contact_id and i.message_id]


def parse_comments(payload: dict) -> list[Comment]:
    """Instagram `comments` webhook changes; our own comments and replies are skipped."""
    out: list[Comment] = []
    if payload.get("object") != "instagram":
        return out
    for entry in payload.get("entry") or []:
        account = str(entry.get("id", ""))
        for change in entry.get("changes") or []:
            if change.get("field") != "comments":
                continue
            value = change.get("value") or {}
            sender = value.get("from") or {}
            if not value.get("id") or not sender.get("id") or str(sender["id"]) == account:
                continue
            if value.get("parent_id"):  # a reply inside a thread, usually the business answering
                continue
            out.append(Comment(account, str(value["id"]), str(sender["id"]), str(sender.get("username") or ""),
                               str(value.get("text") or "").strip(), str((value.get("media") or {}).get("id") or ""),
                               float(entry.get("time") or time.time())))
    return [c for c in out if c.account_id and c.text]


def clip(kind: str, text: str) -> str:
    """Instagram limits bytes, WhatsApp characters."""
    limit = LIMITS[kind]
    if kind == INSTAGRAM:
        return text.encode()[:limit].decode(errors="ignore")
    return text[:limit]


class MetaAPI:
    def __init__(self, version: str = "v26.0", client: httpx.AsyncClient | None = None):
        self.version = version
        self.client = client or httpx.AsyncClient(timeout=httpx.Timeout(30.0))

    async def _request(self, method: str, url: str, token: str | None = None, **kwargs) -> dict:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            response = await self.client.request(method, url, headers=headers, **kwargs)
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MetaError(type(exc).__name__) from None
        if response.status_code != 200:
            error = data.get("error") or {}
            raise MetaError(f"{response.status_code} kod={error.get('code')}")
        return data

    async def send_text(self, kind: str, account_id: str, token: str, to: str, text: str) -> str:
        """Returns the platform message id."""
        if kind == WHATSAPP:
            url = f"https://graph.facebook.com/{self.version}/{account_id}/messages"
            body = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": clip(kind, text)}}
        else:
            url = f"https://graph.instagram.com/{self.version}/{account_id}/messages"
            body = {"recipient": {"id": to}, "message": {"text": clip(kind, text)}}
        try:
            data = await self._request("POST", url, token, json=body)
        except MetaError as exc:
            raise MetaError(f"{kind} {exc}") from None
        if kind == WHATSAPP:
            return str((data.get("messages") or [{}])[0].get("id", ""))
        return str(data.get("message_id", ""))

    async def private_reply(self, account_id: str, token: str, comment_id: str, text: str) -> str:
        """Instagram: a DM to whoever wrote the comment. Allowed once per comment, within 7 days."""
        url = f"https://graph.instagram.com/{self.version}/{account_id}/messages"
        body = {"recipient": {"comment_id": comment_id}, "message": {"text": clip(INSTAGRAM, text)}}
        data = await self._request("POST", url, token, json=body)
        return str(data.get("message_id", ""))

    async def instagram_profile(self, token: str, igsid: str) -> tuple[str, str]:
        """(name, username) of someone who messaged the business."""
        data = await self._request("GET", f"https://graph.instagram.com/{self.version}/{igsid}", token,
                                   params={"fields": "name,username"})
        return str(data.get("name") or ""), str(data.get("username") or "")

    async def refresh_instagram_token(self, token: str) -> str:
        """Long-lived Instagram user tokens last 60 days; refreshing gives another 60.
        Only works on a token that is at least 24 hours old and still valid."""
        data = await self._request("GET", "https://graph.instagram.com/refresh_access_token",
                                   params={"grant_type": "ig_refresh_token", "access_token": token})
        if not data.get("access_token"):
            raise MetaError("yenileme yanıtında anahtar yok")
        return str(data["access_token"])

    async def close(self):
        await self.client.aclose()
