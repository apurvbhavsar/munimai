# ws test with fake gemini session, no network needed
import asyncio
import json
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

import app.live as live
from app.main import app
from app.store import STORE


class FakeSession:
    def __init__(self):
        self.q = asyncio.Queue()
        self.sent_audio = 0
        self.tool_responses = []
        self.client_content = []

    async def send_realtime_input(self, audio=None, text=None, audio_stream_end=None, **kw):
        if audio is not None:
            self.sent_audio += 1
            if self.sent_audio == 3:   # after some speech, model calls a tool
                fc = NS(id="c1", name="prepare_transaction",
                        args={"txn_type": "credit_sale", "customer_name": "Sharma ji",
                              "items": [{"name": "Fortune tel", "qty": 5}, {"name": "Parle-G", "qty": 3}]})
                await self.q.put(NS(server_content=None, tool_call=NS(function_calls=[fc]), go_away=None))
        if text:
            await self.q.put(NS(server_content=NS(interrupted=False, input_transcription=NS(text=text),
                                                 output_transcription=None, model_turn=None, turn_complete=False),
                                tool_call=None, go_away=None))

    async def send_tool_response(self, function_responses):
        self.tool_responses.extend(function_responses)
        await self.q.put(NS(server_content=NS(interrupted=False, input_transcription=None,
                                             output_transcription=NS(text="Sharma ji, ₹855 udhaar. Pakka?"),
                                             model_turn=NS(parts=[NS(inline_data=NS(data=b"\x00\x01" * 240))]),
                                             turn_complete=True), tool_call=None, go_away=None))

    async def send_client_content(self, turns=None, turn_complete=True):
        self.client_content.append(turns)

    async def receive(self):
        while True:
            m = await self.q.get()
            yield m


class FakeConnect:
    def __init__(self, sess): self.sess = sess
    async def __aenter__(self): return self.sess
    async def __aexit__(self, *a): return False


def test_ws_roundtrip(monkeypatch):
    STORE.reset()
    sess = FakeSession()
    fake_client = NS(aio=NS(live=NS(connect=lambda model, config: FakeConnect(sess))))
    monkeypatch.setattr(live, "client", lambda: fake_client)
    c = TestClient(app)
    with c.websocket_connect("/ws") as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_text(json.dumps({"type": "text", "text": "Sharma ji ko 5 litre tel"}))
        assert json.loads(ws.receive_text())["type"] == "input_transcript"
        for _ in range(3):
            ws.send_bytes(b"\x00\x00" * 640)
        kinds = []
        got_audio = False
        for _ in range(6):
            msg = ws.receive()
            if msg.get("bytes"):
                got_audio = True
            else:
                kinds.append(json.loads(msg["text"])["type"])
            if "turn_complete" in kinds:
                break
        assert "tool_start" in kinds and "tool_end" in kinds and got_audio
    r = sess.tool_responses[0].response["result"]
    assert r["status"] == "ready" and r["total"] == 855
    # config is valid for the SDK
    assert live.live_config().response_modalities == ["AUDIO"]


def test_rest_and_approval_flow():
    STORE.reset()
    c = TestClient(app)
    d = STORE.prepare_transaction("credit_sale", "Verma", [{"name": "atta", "qty": 2}])
    ap = STORE.confirm_transaction(d["draft_id"])["approval_id"]
    assert c.post(f"/api/approvals/{ap}/approve").json()["status"] == "approved"
    assert c.get("/api/summary").json()["entries"] == 1
    assert c.get("/api/dues?min_days_overdue=30").json()["count"] >= 2
    assert c.get("/").status_code == 200 and c.get("/owner").status_code == 200
    assert c.get("/static/app.js").status_code == 200


def test_owner_decision_kept_until_session_reconnects():
    import asyncio as aio
    live.PENDING.clear(); live.SESSIONS.clear()
    aio.run(live.broadcast_event("Owner APPROVED"))
    assert live.PENDING == ["Owner APPROVED"]
    live.PENDING.clear()
