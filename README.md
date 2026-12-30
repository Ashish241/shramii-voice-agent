# Repair Visit Voice Agent

A reproducible text simulation of tomorrow’s repair calls. The mock roster has 10 visits, 3 technicians, and 4 waiting-list customers. No phone numbers or dialler are used. The integration design describes how a provider could supply keypad events or Hindi and English speech transcripts.

## Run

Requires Python 3.12 or 3.13. Docker Compose is needed for the database demo.

```sh
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
python -X utf8 demo.py

docker compose up -d --wait
python -X utf8 demo.py --persist
```

The default date is tomorrow in Asia/Kolkata. Use `--date YYYY-MM-DD` to replay the fixture on a specific date. Use `--interactive --output interactive-evidence` to enter a keypad choice and free text for the first mock caller. A blank line ends a reply. The default simulation needs no model or tracing credentials and exercises the LangGraph in both runs. The local bilingual extractor supports the supplied English/Hindi phrasing, exact times, and common policy signals. Complex paraphrases may require manual review.

For hosted extraction, copy `.env.example` to `.env`, set `OPENAI_API_KEY`, and run `python demo.py --hosted-model`. LangChain uses a bilingual extraction prompt and `ChatOpenAI.with_structured_output(Details)`. In local mode, a LangChain runnable uses deterministic extraction and Pydantic validates the same fields. The FAQ retriever matches a small set of supported English and Hindi phrases, then returns the stored passage with its source ID. A missing or ambiguous match creates a human handoff. For example, the inspection fee is ₹299, while a repair total requires assessment.

## How it works

1. `calling` logs the prompt, simulated keypad event or no-answer status, and response. Confirm and reschedule route to `detail`.
2. `detail` asks for issue, landmark, and preferred slot. It extracts the structured record and retrieves FAQ passages when needed.
3. `decision` uses code to check urgent signals, opt-outs, availability, missing details, and slot occupancy. It produces an action and one-line reason. `human_handoff` prepares a dispatcher queue entry.
4. The batch starts with all 10 slots reserved and processes these visits in fixture order. Held visits remain unavailable for other bookings until a dispatcher resolves them. A true cancellation, explicit absence, move, or urgent exception can release a slot. The batch then fills released slots using the highest-ranked eligible customer who preapproved that time.

## Storage and verification

- **PostgreSQL** is the source of truth for customers, technicians, original visits, waiting list, keypad outcomes, and final reservations. Foreign keys keep the booking records consistent. The primary key on `(service_date, technician_id, slot)` blocks duplicate reservations even when two writers try to reserve the same window. A held slot also occupies that key. [Schema](database/schema.sql) · [Tomorrow by technician](database/tomorrows_schedule.sql)
- **MongoDB** holds transcripts, structured details, FAQ evidence, decision logs, and the human handoff. A single document preserves the full conversation and decision even as transcript and extraction structures evolve. [Open handoff query](database/human_cases.js)
- A transactional PostgreSQL outbox drives MongoDB upserts by stable audit ID. An interrupted write can be replayed without creating another document. This mock writer replaces the fixture's schedule snapshot for the selected day. The production design uses per-visit booking changes.

```sh
docker compose exec -T postgres psql -U repair -d repair < database/tomorrows_schedule.sql
docker compose exec -T mongo mongosh --quiet < database/human_cases.js
```

On PowerShell, use `Get-Content -Raw database/tomorrows_schedule.sql | docker compose exec -T postgres psql -U repair -d repair`. Use the same pipeline for the Mongo script. [Verified database results](evidence/database-results.json) include the schedule rows, an urgent saved document, and all open cases.

## Traces and submission files

The [successful LangSmith trace](https://aws.smith.langchain.com/public/d981f3e4-f6dc-4d20-85fa-8c88015c7532/r) confirms V10 after a grounded FAQ reply. The [failed-extraction LangSmith trace](https://aws.smith.langchain.com/public/cc4a243a-dce7-45e9-a61a-3e3c2dd87d28/r) records an injected extraction outage and the resulting dispatcher handoff. Both use mock data.

To create your own share links, set `LANGSMITH_API_KEY` and your region’s `LANGSMITH_ENDPOINT` in the environment or `.env`, then run `python demo.py --share-traces`.

- [Agent flow diagram](docs/agent-flow.svg)
- [Three-minute demo video](https://github.com/Ashish241/shramii-voice-agent/releases/download/v1.0.0/repair-visit-demo.mp4)
- [One-page integration design](docs/integration-design.pdf)
- [Eight test-case results](docs/test-results.md) and [full replay evidence](evidence/scenario-results.json)
- [Ten labeled JSONL samples](data/training.jsonl)
- [Successful local trace](evidence/trace-successful.json) and [failed extraction local trace](evidence/trace-failed.json)
