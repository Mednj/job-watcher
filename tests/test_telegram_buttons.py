import json

import httpx

from app.config import Settings
from app.models import Job, SearchInput
from app.monitor import Monitor
from app.store import Store
from app.telegram import alert_buttons, parse_callback


def test_buttons_round_trip_and_reject_garbage():
    markup = alert_buttons(123)
    datas = [button["callback_data"] for button in markup["inline_keyboard"][0]]
    assert datas == ["a:123", "n:123", "b:123"]
    assert all(len(data.encode()) <= 64 for data in datas)
    assert parse_callback("a:123") == ("applied", 123)
    assert parse_callback("n:7") == ("not_relevant", 7)
    assert parse_callback("b:7") == ("block", 7)
    for bad in ("done", "x:1", "a:", "a:1;drop", None, "b:-1"):
        assert parse_callback(bad) is None


def setup(tmp_path):
    store = Store(str(tmp_path / "buttons.sqlite3"))
    saved = store.add_search(SearchInput(name="Cloud", source="linkedin", keywords="cloud"))
    config = SearchInput.model_validate(saved).for_source("linkedin")
    store.record_scan(saved["id"], config, [
        Job("linkedin", "1", "Cloud engineer", "Orange", "Paris", "https://x.test/1"),
    ], 1)
    store.save_telegram_settings(1, "secret", "42")
    return store


async def test_button_taps_update_the_account_and_ignore_other_chats(tmp_path):
    store = setup(tmp_path)
    job = store.next_delivery()
    calls = []
    taps = [
        {"update_id": 10, "callback_query": {"id": "q1", "data": f"a:{job['job_id']}",
                                             "message": {"message_id": 5, "chat": {"id": 42}}}},
        {"update_id": 11, "callback_query": {"id": "q2", "data": f"b:{job['job_id']}",
                                             "message": {"message_id": 5, "chat": {"id": 999}}}},
        {"update_id": 12, "callback_query": {"id": "q3", "data": f"n:{job['job_id']}",
                                             "message": {"message_id": 5, "chat": {"id": 42}}}},
    ]

    def handler(request):
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content)
        calls.append((method, body))
        if method == "getUpdates":
            pending = [t for t in taps if t["update_id"] >= body.get("offset", 0)]
            return httpx.Response(200, json={"ok": True, "result": pending})
        return httpx.Response(200, json={"ok": True, "result": True})

    monitor = Monitor(store, Settings())
    monitor.callback_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    user = store.bot_users()[0]
    await monitor.poll_buttons(user)
    state = store.jobs()[0]
    assert state["applied"] is True
    assert state["feedback"] == "not_relevant"
    # The tap from another chat did not block the company.
    assert store.banned_recruiters() == []
    answers = [body["text"] for method, body in calls if method == "answerCallbackQuery"]
    assert answers == [
        "✓ Marked as applied", "This alert is no longer available.", "✓ Marked not relevant",
    ]
    edits = [body for method, body in calls if method == "editMessageReplyMarkup"]
    assert len(edits) == 2 and edits[0]["message_id"] == 5
    # The next poll starts after the last update, so taps are handled once.
    calls.clear()
    await monitor.poll_buttons(user)
    assert [method for method, _ in calls] == ["getUpdates"]
    assert calls[0][1]["offset"] == 13

    block = {"update_id": 20, "callback_query": {
        "id": "q4", "data": f"b:{job['job_id']}", "message": {"message_id": 5, "chat": {"id": 42}},
    }}
    taps.append(block)
    await monitor.poll_buttons(user)
    assert [ban["name"] for ban in store.banned_recruiters()] == ["Orange"]
    await monitor.callback_client.aclose()
    store.close()


async def test_alerts_carry_buttons_and_telegram_errors_never_break_polling(tmp_path):
    store = setup(tmp_path)
    sent = []

    def handler(request):
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "getUpdates":
            raise httpx.ConnectError("down")
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    monitor = Monitor(store, Settings())
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monitor.telegram_client = monitor.callback_client = client
    await monitor.deliver_one(store.next_delivery())
    assert sent[0]["reply_markup"]["inline_keyboard"][0][0]["text"] == "✓ Applied"
    await monitor.poll_buttons(store.bot_users()[0])  # a failing poll is silent
    off = Monitor(store, Settings(telegram_buttons=False))
    off.telegram_client = client
    store.db.execute("UPDATE user_job_state SET status='pending'")
    store.db.commit()
    await off.deliver_one(store.next_delivery())
    assert "reply_markup" not in sent[-1]
    await client.aclose()
    store.close()
