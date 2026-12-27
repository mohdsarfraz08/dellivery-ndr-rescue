# Dellivery NDR Rescue Pilot

Automated Non-Delivery Report (NDR) rescue engine and Gurugram Ops Desk Console. Intercepts failed delivery events, scrubs PII before calling Gemini (`gemini-2.5-flash`), routes customer replies through a deterministic state machine, and queues verified re-attempts back to the courier partner.

## Pilot Targets

| Metric | Baseline | Target |
| :--- | :--- | :--- |
| RTO Rate | 31% | < 24% |
| Re-attempt Success | — | > 70% |
| Resolution SLA | — | < 2 hours |
| Cost per Rescued Shipment | — | ≤ ₹10 |

## Architecture & Guardrails

* **Pre-LLM `STOP` Interception:** Opt-out keywords bypass the LLM entirely and transition the case directly to `OPTED_OUT`.
* **Pre-LLM PII Redaction:** Tokens such as `[PINCODE_1]`, phone numbers, and customer identifiers are scrubbed before reaching `gemini-2.5-flash` and re-hydrated strictly for Ops Desk display.
* **Post-LLM Policy Guard:** Blocks unauthorized discounts, refunds, or policy violations before responses reach the customer.
* **Deterministic State Machine:** Strictly enforces valid `ReasonCode` transitions (`CUSTOMER_NOT_REACHABLE`, `FUTURE_DELIVERY_REQUESTED`, `ADDRESS_ISSUE`, `COD_NOT_READY`, `CUSTOMER_REFUSED`) with durable SQLite persistence (`ndr_rescue.db`).
* **Human Takeover:** One-click override pauses bot replies on any active case and hands control to the Gurugram Ops Desk.

### Documentation
* [Architecture](docs/ARCHITECTURE.md)
* [State Machine](docs/STATE_MACHINE.md)
* [Guardrails](docs/GUARDRAILS.md)
* [Cost Analysis](docs/COST_ANALYSIS.md)

## Quickstart

### 1. Backend (FastAPI + SQLite)
```bash
# Activate virtual environment (Windows PowerShell)
.\.venv\Scripts\Activate.ps1
# macOS / Linux: source .venv/bin/activate

# Install dependencies
python -m pip install -e ".[dev]"

# Configure environment
cp .env.example .env
# Add your GEMINI_API_KEY to .env

# Run FastAPI server
python -m uvicorn src.api.main:app --reload
```
* Swagger UI: `http://127.0.0.1:8000/docs`
* Health check: `http://127.0.0.1:8000/health`

### 2. Frontend (Gurugram NDR Desk Console)
```bash
cd frontend
npm ci
npm run dev
```
Open `http://localhost:5173`.

### 3. Console login

- Username: `admin`
- Password: `ndr-admin`

Set `CONSOLE_USERNAME` and `CONSOLE_PASSWORD` in the deployment environment to replace these demo credentials.

The customer chat is public at `http://localhost:5173/chat` and uses the server-side `TMS_API_KEY`; the browser never receives the key.

### 4. Customer chat

Open `http://localhost:5173/chat`, enter a valid AWB, and send replies in English, Hinglish, Hindi, or Tamil.

### 5. Seed Demo Cases
With the backend running in another terminal:
```bash
python scripts/seed_demo.py
```
Populates 5 realistic Gurugram NDR cases (`NDR-GUR-101` to `NDR-GUR-105`) across all reason codes, including `RESCUED`, `VALIDATING`, `AWAITING_INPUT`, and `OPTED_OUT`.

## API Endpoints

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Service health check |
| `GET` | `/kpis` | Live totals, rescue rate, escalations, and opt-outs |
| `GET` | `/cases` | List active NDR cases |
| `GET` | `/cases/{ndr_id}` | Fetch case metadata and message thread |
| `POST` | `/cases/{ndr_id}/takeover` | Toggle human takeover / resume bot |
| `POST` | `/webhook/chat` | Process inbound customer reply through guardrails & state machine |
| `POST` | `/api/admin/login` | Authenticate the console |
| `POST` | `/api/chat/start` | Open a public AWB customer chat |
| `GET` | `/api/chat/{conversation_id}` | Read public customer chat history |

## Verification & CI

Both backend and frontend checks run in GitHub Actions (`.github/workflows/ci.yml`) on every push and PR to `main`:

```bash
# Backend
python -m ruff check src/ tests/
python -m pytest -v

# Frontend
cd frontend
npm run lint
npm run build
```

## Project Structure

```text
dellivery-ndr-rescue/
├── .github/workflows/ci.yml   # Backend (Ruff + pytest) & frontend (ESLint + build) CI
├── docs/                      # Architecture, state machine, guardrails, cost analysis
├── frontend/                  # React + Tailwind + Vite Gurugram Ops Desk Console
├── scripts/seed_demo.py       # Demo case seeder across all 5 ReasonCodes
├── src/                       # FastAPI app, state machine, PII redactor, policy guard, SQLite
├── tests/                     # Unit tests (17/17 passing)
├── .env.example               # Environment variable template
└── pyproject.toml
```

**Live demo:** https://dellivery-ndr-rescue-ceul.onrender.com/ (customer chat at `/chat`)

## Feature Status

Implemented: TMS polling, confirmed TMS writes, STOP handling, PII redaction, deterministic state handling, eval endpoints, public customer chat, console filters, human takeover, shipment timeline, and console login.

Known limits: Render's free tier sleeps and may reset demo SQLite data; the first request can be slow; the rule-based fallback misses many unsupported phrasings.

## AI Usage Log

- Copilot: frontend implementation, API integration, lint/build fixes, documentation, and Git workflow.
- Claude: used for product and implementation planning.
- Gemini: runtime intent extraction in the NDR state machine.

> [!WARNING]
> Hosted on Render's free tier: the first request may take about a minute, and demo data resets when the service restarts.
