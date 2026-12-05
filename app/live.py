# browser websocket <-> gemini live session
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from .prompt import SYSTEM_PROMPT
from .store import STORE
from .tools import TOOLS, dispatch

log = logging.getLogger("munim.live")

MODEL = os.getenv("MUNIM_MODEL", "gemini-3.8-live")
VOICE = os.getenv("MUNIM_VOICE", "")  # e.g. "Kore"; empty = model default
IN_RATE = 16000

_client: genai.Client | None = None
SESSIONS: set["LiveBridge"] = set()
PENDING: list[str] = []  # events that came in while no voice session was open


def client() -> genai.Client:
    global _client
    if _client is None:
        # uses vertex if GOOGLE_GENAI_USE_VERTEXAI=true, otherwise api key from env
        _client = genai.Client()
    return _client


def live_config() -> types.LiveConnectConfig:
    cfg = dict(
        response_modalities=["AUDIO"],
        system_instruction=SYSTEM_PROMPT,
        tools=TOOLS,
        input_audio_transcription={},
        output_audio_transcription={},
        context_window_compression={"sliding_window": {}},
        realtime_input_config={"automatic_activity_detection": {
            "silence_duration_ms": int(os.getenv("MUNIM_SILENCE_MS", "500")),
            "prefix_padding_ms": 100,
        }},
    )
    if VOICE:
        cfg["speech_config"] = {"voice_config": {"prebuilt_voice_config": {"voice_name": VOICE}}}
    return types.LiveConnectConfig(**cfg)


class LiveBridge:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.session = None
        self.closed = False

    async def send_json(self, obj: dict) -> None:
        if not self.closed:
            try:
                await self.ws.send_text(json.dumps(obj, ensure_ascii=False))
            except Exception:
                self.closed = True

    async def notify(self, text: str) -> None:
        # push app events (owner approved etc) into the convo so agent speaks it
        if self.session and not self.closed:
            await self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": f"[SYSTEM EVENT] {text}"}]}, turn_complete=True)

    async def run(self) -> None:
        await self.ws.accept()
        try:
            async with client().aio.live.connect(model=MODEL, config=live_config()) as session:
                self.session = session
                SESSIONS.add(self)
                STORE.log("system", "Voice session started", MODEL)
                await self.send_json({"type": "ready", "model": MODEL})
                while PENDING:  # owner replied while we were reconnecting
                    await self.notify(PENDING.pop(0))
                up = asyncio.create_task(self._upstream())
                down = asyncio.create_task(self._downstream())
                done, pending = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
                for t in pending:
                    t.cancel()
                for t in done:
                    if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                        raise t.exception()
        except WebSocketDisconnect:
            pass
        except Exception as e:  # show model/auth errors in UI
            log.exception("live session failed")
            await self.send_json({"type": "error", "message": f"{type(e).__name__}: {e}"})
        finally:
            self.closed = True
            SESSIONS.discard(self)
            STORE.log("system", "Voice session ended")
            try:
                await self.ws.close()
            except Exception:
                pass

    async def _upstream(self) -> None:
        mime = f"audio/pcm;rate={IN_RATE}"
        while True:
            msg = await self.ws.receive()
            if msg.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect()
            if msg.get("bytes"):
                await self.session.send_realtime_input(audio=types.Blob(data=msg["bytes"], mime_type=mime))
            elif msg.get("text"):
                data = json.loads(msg["text"])
                if data.get("type") == "text" and data.get("text"):
                    await self.session.send_realtime_input(text=data["text"])
                elif data.get("type") == "audio_end":
                    await self.session.send_realtime_input(audio_stream_end=True)

    async def _downstream(self) -> None:
        while True:
            got = 0
            async for m in self.session.receive():
                got += 1
                sc = m.server_content
                if sc:
                    if sc.interrupted:
                        await self.send_json({"type": "interrupted"})
                        STORE.log("voice", "Barge-in: agent interrupted by merchant")
                    if sc.input_transcription and sc.input_transcription.text:
                        await self.send_json({"type": "input_transcript", "text": sc.input_transcription.text})
                    if sc.output_transcription and sc.output_transcription.text:
                        await self.send_json({"type": "output_transcript", "text": sc.output_transcription.text})
                    if sc.model_turn:
                        for p in sc.model_turn.parts or []:
                            if p.inline_data and p.inline_data.data:
                                await self.ws.send_bytes(p.inline_data.data)
                    if sc.turn_complete:
                        await self.send_json({"type": "turn_complete"})
                if m.tool_call:
                    responses = []
                    for fc in m.tool_call.function_calls or []:
                        t0 = time.time()
                        await self.send_json({"type": "tool_start", "name": fc.name, "args": fc.args or {}})
                        result = await asyncio.to_thread(dispatch, fc.name, dict(fc.args or {}))
                        ms = round((time.time() - t0) * 1000)
                        await self.send_json({"type": "tool_end", "name": fc.name, "ms": ms,
                                              "status": result.get("status") if isinstance(result, dict) else None})
                        responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response={"result": result}))
                    await self.session.send_tool_response(function_responses=responses)
                if m.go_away:
                    await self.send_json({"type": "notice", "message": "Session ending soon; it will reconnect."})
            # receive() stops after every turn so keep looping
            if got == 0:
                raise ConnectionError("Gemini Live session closed")


async def broadcast_event(text: str) -> None:
    if not SESSIONS:
        PENDING.append(text)
        return
    for s in list(SESSIONS):
        try:
            await s.notify(text)
        except Exception:
            log.exception("notify failed")
