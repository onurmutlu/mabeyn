from tests.conftest import (OWNER, connection, customer_msg, hook, init_data, owner_msg, setup_ready)


def report(client, user=OWNER):
    return client.get("/api/report", headers=init_data(user)).json()


def test_report_counts_answers_handoffs_and_open_questions(client, llm):
    setup_ready(client)
    llm.say("1200 TL")
    hook(client, customer_msg("Fiyat?", sender=701))
    llm.say("Kontrol edip döneceğim", handoff=True, reason="bilgi yok")
    hook(client, customer_msg("Glütensiz var mı?", sender=702))
    data = report(client)
    assert (data["chats"], data["without_human"], data["replies"], data["handoffs"]) == (2, 1, 2, 1)
    assert data["questions"][0]["question"] == "Glütensiz var mı?"


def test_chat_the_owner_typed_in_needed_a_person(client, llm):
    setup_ready(client)
    hook(client, customer_msg())
    hook(client, owner_msg())
    assert report(client)["without_human"] == 0


def test_wrong_answer_can_be_marked_only_by_its_owner(client):
    setup_ready(client)
    hook(client, customer_msg())
    messages = client.get("/api/chats/700/messages", headers=init_data()).json()
    answer = next(m for m in messages if m["role"] == "assistant")
    url = f"/api/messages/{answer['id']}/flag"
    assert client.post(url, json={"wrong": True}, headers=init_data(12345)).status_code == 404
    assert client.post(url, json={"wrong": True}, headers=init_data()).status_code == 200
    assert report(client)["wrong"] == 1
    client.post(url, json={"wrong": False}, headers=init_data())
    assert report(client)["wrong"] == 0
    assert report(client, 12345)["chats"] == 0


def test_template_blanks_block_switching_on(client):
    hook(client, connection())
    client.put("/api/profile", json={"business_name": "A", "knowledge": "Fiyat: ___ TL"}, headers=init_data())
    response = client.post("/api/active", json={"active": True}, headers=init_data())
    assert response.status_code == 400 and "___" in response.json()["detail"]
