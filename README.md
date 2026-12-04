# MunimAI — *Bolo. Hisaab ho gaya.*

**A real-time voice agent for India's kirana, wholesale and distributor counters, built on the Gemini Live API.**
The merchant speaks in Hinglish, Hindi, Gujarati, Marathi or Tamil, mid-rush at a noisy counter. MunimAI understands, checks business rules, reads the entry back, and only after a "haan" completes the whole workflow: **khata (ledger) entry → stock update → GST bill → WhatsApp receipt with UPI pay-link**. A person is pulled in only for exceptions, such as an over-limit sale the owner approves on WhatsApp.

Built for **Build with Gemini** (Hack2skill × Google Cloud), problem statement **PS 02 – Voice-Driven Agentic Workflow Automation**.

> Voice → Understanding → Gemini reasoning → Action execution → Measurable outcome

## What the demo shows

| Requirement | Where to see it |
|---|---|
| Live voice, natural turn-taking, **interruption / spoken correction** | "Sharma ji ko 5 litre Fortune tel aur do Parle-G udhaar… *nahi nahi, teen*" → the agent re-prices the draft. Barge-in while it talks; the UI shows **↯ interrupted** |
| **Code-switched speech + background noise** | Hinglish/Gujarati input; the **Simulate shop noise** toggle mixes crowd noise into the mic stream sent to Gemini |
| **Multi-step workflow with real backend actions** | `prepare_transaction` → spoken read-back → `confirm_transaction` posts khata + stock + bill + WhatsApp receipt + UPI link |
| **Exceptions & human-in-the-loop** | Over credit limit / 45+ days overdue → owner gets a WhatsApp-style approval on `/owner`; duplicates within 2 min, unknown items, low stock, below-floor price, low-confidence audio → one clarifying question |
| **Transaction safety** | No write without explicit confirmation; drafts are superseded on correction; 5-minute voice **undo** |
| **Visible latency + workflow visibility** | ⚡ latency badge (end of speech → first audio), live **Agent action trace** with per-tool timings |
| **Gemini Enterprise** | `adk_agent/munim_backoffice` — ADK agent on Vertex AI Agent Engine, registered in a Gemini Enterprise app so owners/accountants can ask "*Is mahine sabse zyada udhaar kiska hai?*" over the same live khata |

## Architecture

```
Browser (PWA)  ──16 kHz PCM / WebSocket──▶  Cloud Run: FastAPI "munimai"  ──Live API (bidi)──▶  Gemini Live (native audio, Vertex AI)
 mic · speaker · trace · khata                │   ▲ tool calls (function calling)
 /owner (WhatsApp-style approvals)            ▼   │
                                        MunimStore: khata · stock · credit rules · drafts · approvals · WhatsApp/UPI outbox (mocked)
                                              ▲
Gemini Enterprise app ──▶ ADK agent (Agent Engine) ──REST /api/*──┘
```

* **`app/live.py`** — WebSocket ↔ Gemini Live bridge: streams audio both ways, forwards transcriptions, handles `interrupted`, executes tool calls, injects owner decisions back into the live conversation (`send_client_content`).
* **`app/store.py`** — the business core (two-phase commit: *prepare → read back → confirm*), fuzzy Hinglish matching for items and customers ("tel", "cheeni", "Sharma uncle"), credit/duplicate/stock/price-floor rules, approvals, undo.
* **`app/tools.py`** — 9 function declarations exposed to Gemini.
* **`static/`** — voice UI (AudioWorklet capture, 24 kHz playback with barge-in flush), owner phone view.
* **`adk_agent/`** — ADK back-office agent for Agent Engine + Gemini Enterprise.

Demo data is in memory (single Cloud Run instance, min = max = 1) so the demo is self-contained; WhatsApp and UPI are mocked.

## Run locally

```bash
pip install -r requirements.txt
# Option A: Vertex AI
export GOOGLE_GENAI_USE_VERTEXAI=true GOOGLE_CLOUD_PROJECT=<project> GOOGLE_CLOUD_LOCATION=us-central1
gcloud auth application-default login
# Option B: Gemini API key
export GOOGLE_API_KEY=<key>
uvicorn app.main:app --port 8080   # open http://localhost:8080 (Chrome), allow the mic
```

Model is configurable with `MUNIM_MODEL` (default `gemini-3.8-live`); optional `MUNIM_VOICE`.

## Deploy to Cloud Run

```bash
git clone https://github.com/<you>/munimai && cd munimai
./deploy.sh <PROJECT_ID> asia-south1
```

## Gemini Enterprise (back-office agent)

```bash
cd adk_agent
cp munim_backoffice/.env.example munim_backoffice/.env   # set project + MUNIM_API_URL = Cloud Run URL
adk web                                                    # try locally
adk deploy agent_engine --project <PROJECT_ID> --region us-central1 --display_name "MunimAI Back-office" munim_backoffice
```
Then in Google Cloud console → **Gemini Enterprise** → your app → **Agents → Add agent → Custom agent via Agent Engine**, paste the reasoning-engine resource path.

## Tests

```bash
pip install pytest httpx && python -m pytest -q
```
Covers the full voice-transaction flow with corrections, duplicates, over-limit approvals/rejections, payments, undo, reminders, and an end-to-end WebSocket round-trip against a fake Live session.

## Impact targets (pilot)
~80% less time per entry than typing into an app · sub-second voice response · >90% entries with no human touch · 15–25% faster collections through WhatsApp + UPI reminders · ≈ ₹0.5–1 model + cloud cost per voice transaction.
