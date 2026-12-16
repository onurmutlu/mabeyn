import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.meta import MetaError, clip, seal
from tests.conftest import ADMIN, OWNER, init_data, make_settings

APP_SECRET, VERIFY, KEY, NUMBER, IG = "meta-secret", "v" * 20, "k" * 40, "111222333", "178900001"


class FakeMeta:
    def __init__(self):
        self.sent, self.fail = [], False

    async def send_text(self, kind, account_id, token, to, text):
        if self.fail:
            raise MetaError("down")
        self.sent.append((kind, account_id, token, to, text))
        return f"out-{len(self.sent)}"


@pytest.fixture
def meta():
    return FakeMeta()


@pytest.fixture
def mc(api, llm, store, meta):
    settings = make_settings(meta_app_id="42", meta_app_secret=APP_SECRET, meta_verify_token=VERIFY, channel_key=KEY)
    with TestClient(create_app(settings, store, api, llm, meta)) as client:
        store.add_channel(OWNER, "whatsapp", NUMBER, seal("wa-token", KEY))
        store.add_channel(OWNER, "instagram", IG, seal("ig-token", KEY))
        client.put("/api/profile", json={"business_name": "SiyahKare", "knowledge": "Demo ücretsiz."},
                   headers=init_data())
        client.post("/api/active", json={"active": True}, headers=init_data())
        yield client


def post(client, payload, secret=APP_SECRET):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/meta/webhook", content=body, headers={"X-Hub-Signature-256": sig})


def wa(text="Fiyat?", mid="wamid.1", sender="905550000000", kind="text", number=NUMBER, stamp=None):
    message = {"from": sender, "id": mid, "timestamp": str(int(stamp or time.time())), "type": kind}
    if kind == "text":
        message["text"] = {"body": text}
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": number}, "contacts": [{"wa_id": sender, "profile": {"name": "Ali"}}],
        "messages": [message]}}]}]}


def ig(text="Merhaba", mid="m1", echo=False, app_id=None):
    message = {"mid": mid, "text": text}
    if echo:
        message["is_echo"] = True
    if app_id:
        message["app_id"] = app_id
    a, b = (IG, "555") if echo else ("555", IG)
    return {"object": "instagram", "entry": [{"id": IG, "messaging": [
        {"sender": {"id": a}, "recipient": {"id": b}, "timestamp": int(time.time() * 1000), "message": message}]}]}


def chats(client):
    return client.get("/api/chats", headers=init_data()).json()


def test_verification_handshake(mc):
    ok = mc.get("/meta/webhook", params={"hub.mode": "subscribe", "hub.verify_token": VERIFY, "hub.challenge": "123"})
    assert ok.status_code == 200 and ok.text == "123"
    assert mc.get("/meta/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "x"}).status_code == 403


def test_unsigned_or_forged_webhook_is_refused(mc, meta):
    assert mc.post("/meta/webhook", json=wa()).status_code == 403
    assert post(mc, wa(), secret="wrong").status_code == 403
    assert not meta.sent


def test_meta_routes_are_closed_when_not_configured(client):
    assert post(client, wa()).status_code == 403


def test_whatsapp_reply_discloses_ai_once_and_ignores_redelivery(mc, meta, llm):
    llm.say("Demo ücretsiz.")
    assert post(mc, wa()).status_code == 200
    post(mc, wa())  # Meta redelivery
    assert len(meta.sent) == 1
    kind, account, token, to, text = meta.sent[0]
    assert (kind, account, token, to) == ("whatsapp", NUMBER, "wa-token", "905550000000")
    assert text.startswith("🤖") and text.endswith("Demo ücretsiz.")
    assert "WhatsApp mesaj asistanısın" in llm.prompts[-1][0]
    post(mc, wa("Peki?", "wamid.2"))
    assert not meta.sent[-1][4].startswith("🤖")
    assert chats(mc)[0]["channel"] == "whatsapp" and chats(mc)[0]["chat_id"] < 0


def test_handoff_silences_and_owner_can_answer_from_panel(mc, meta, llm, api):
    llm.say("Aktarıyorum.", handoff=True, reason="pazarlık")
    post(mc, wa("İndirim olur mu?"))
    assert api.of("sendMessage")[-1]["chat_id"] == OWNER
    post(mc, wa("Orada mısınız?", "wamid.2"))
    assert len(meta.sent) == 1
    chat_id = chats(mc)[0]["chat_id"]
    reply = mc.post(f"/api/chats/{chat_id}/reply", json={"text": "Ben bakıyorum"}, headers=init_data())
    assert reply.status_code == 200 and meta.sent[-1][4] == "Ben bakıyorum"
    assert [m["role"] for m in reply.json()][-1] == "owner"
    for url in (f"/api/chats/{chat_id}/messages", f"/api/chats/{chat_id}/reply"):
        method = mc.get if url.endswith("messages") else mc.post
        kwargs = {} if url.endswith("messages") else {"json": {"text": "x"}}
        assert method(url, headers=init_data(OWNER + 1), **kwargs).status_code == 404


def test_panel_reply_is_blocked_after_24_hours(mc, meta):
    post(mc, wa(stamp=time.time() - 25 * 3600))
    assert not meta.sent  # stale backlog is never answered
    chat_id = chats(mc)[0]["chat_id"]
    r = mc.post(f"/api/chats/{chat_id}/reply", json={"text": "geç"}, headers=init_data())
    assert r.status_code == 409 and not meta.sent


def test_media_goes_to_the_owner(mc, meta):
    post(mc, wa(kind="image"))
    assert not meta.sent and chats(mc)[0]["status"] == "handoff"


def test_failed_send_hands_off(mc, meta):
    meta.fail = True
    post(mc, wa())
    assert chats(mc)[0]["status"] == "handoff"


def test_instagram_echo_of_owner_pauses_but_our_own_does_not(mc, meta):
    post(mc, ig())
    assert meta.sent[0][0] == "instagram" and meta.sent[0][2] == "ig-token"
    post(mc, ig("x", "out-1", echo=True))
    post(mc, ig("y", "other", echo=True, app_id="42"))
    assert not chats(mc)[0]["paused"]
    post(mc, ig("Ben yazdım", "m-owner", echo=True))
    assert chats(mc)[0]["paused"]
    post(mc, ig("?", "m2"))
    assert len(meta.sent) == 1


def test_unknown_number_and_inactive_assistant_send_nothing(mc, meta):
    post(mc, wa(number="999"))
    mc.post("/api/active", json={"active": False}, headers=init_data())
    post(mc, wa(mid="wamid.9"))
    assert not meta.sent


def test_channel_cannot_be_taken_over_and_tokens_are_encrypted(mc, store):
    with pytest.raises(ValueError):
        store.add_channel(OWNER + 1, "whatsapp", NUMBER, "x")
    assert "wa-token" not in store.channel_by_external("whatsapp", NUMBER)["token"]


def test_retention_and_erasure(mc, store):
    post(mc, wa())
    chat_id = chats(mc)[0]["chat_id"]
    assert store.purge(time.time() + 1) >= 2 and not store.history(OWNER, chat_id, 10)
    assert store.find_contacts("905550000000") == [chat_id]
    store.erase_contact(chat_id)
    assert not chats(mc)


def test_own_business_has_no_quota(api, llm, store):
    app = create_app(make_settings(trial_replies=0), store, api, llm)
    store.ensure_account(ADMIN)
    assert app.state.service.allowance(store.account(ADMIN))["plan"] == "internal"


def test_instagram_text_is_clipped_by_bytes():
    assert len(clip("instagram", "ş" * 900).encode()) <= 1000
