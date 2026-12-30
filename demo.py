"""Run the ten mock calls, build the schedule, and optionally publish evidence."""

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
from time import sleep
from uuid import uuid4

from dotenv import load_dotenv
from langchain_core.tracers.context import collect_runs
from langsmith import Client, tracing_context
from langsmith.utils import LangSmithNotFoundError

from agent import FOLLOWUP, IVR, build_graph
from extraction import DATA
from storage import audit_documents, persist

ROOT = Path(__file__).parent
IST = timezone(timedelta(hours=5, minutes=30))


def run_call(graph, visit, schedule, technicians, **config) -> dict:
    state = {"visit": visit, "schedule": list(schedule), "technicians": technicians}
    nodes = []
    for update in graph.stream(state, config=config, stream_mode="updates"):
        for name, fields in update.items():
            nodes.append(name)
            state.update(fields)
    return {**state, "nodes": nodes}


def replay(fixture: dict, hosted: bool = False) -> tuple[list[dict], list[dict], list[dict]]:
    technicians = [tech["id"] for tech in fixture["technicians"]]
    graph = build_graph(hosted=hosted)
    schedule = {
        (visit["technician"], visit["slot"]): {
            "visit_id": visit["id"], "customer": visit["customer"], "technician": visit["technician"],
            "slot": visit["slot"], "status": "held", "reason": "Awaiting customer response.",
        }
        for visit in fixture["visits"]
    }
    calls, freed = [], []
    for visit in fixture["visits"]:
        call = run_call(graph, visit, schedule.values(), technicians, run_name=f"Mock call {visit['id']}")
        calls.append(call)
        decision = call["decision"]
        original = visit["technician"], visit["slot"]
        if decision["status"] == "released":
            del schedule[original]
            freed.append(original)
        elif decision["action"] in ("confirmed", "moved"):
            entry = schedule.pop(original)
            target = decision["technician"], decision["slot"]
            if target != original:
                freed.append(original)
            schedule[target] = dict(entry, technician=target[0], slot=target[1],
                                    status="scheduled", reason=decision["reason"])
        else:
            schedule[original]["reason"] = decision["reason"]

    remaining = sorted(fixture["waiting"], key=lambda item: (item["rank"], item["id"]))
    suppressed = {call["visit"]["customer"] for call in calls if call["decision"]["suppress_calls"]}
    for key in sorted(set(freed) - schedule.keys(), key=lambda item: (item[1], item[0])):
        technician, slot = key
        candidate = next((item for item in remaining if item["preapproved"] and slot in item["slots"]
                          and item["customer"] not in suppressed), None)
        if candidate:
            remaining.remove(candidate)
            schedule[key] = {
                "waiting_id": candidate["id"], "customer": candidate["customer"], "technician": technician,
                "slot": slot, "status": "waitlist",
                "reason": f"Highest-ranked available waitlist customer who preapproved {slot}.",
            }
    return calls, [schedule[key] for key in sorted(schedule)], remaining


def trace_pair(fixture: dict, publish: bool = False, labels=("successful", "failed")) -> dict:
    client = Client() if publish else None
    project = os.getenv("LANGSMITH_PROJECT") or "shramii-voice-agent"
    technicians = [item["id"] for item in fixture["technicians"]]
    visit = fixture["visits"][-1]
    result = {}
    for label in labels:
        fail = label == "failed"
        run_id = uuid4()
        with tracing_context(enabled=publish, client=client, project_name=project), collect_runs() as collected:
            state = run_call(build_graph(fail_extraction=fail), visit, [], technicians,
                             run_id=run_id, run_name=f"{label.title()} mock call",
                             tags=["mock-data", label])
        expected = "extraction_error" if fail else "confirmed"
        if state["decision"]["action"] != expected:
            raise RuntimeError(f"Trace scenario {label} returned {state['decision']['action']}")
        root = next(run for run in collected.traced_runs if run.id == run_id)
        result[label] = {
            "status": label,
            "run_id": str(run_id),
            "decision": state["decision"],
            "error": state.get("detail_error"),
            "trace": root.model_dump(mode="json", exclude_none=True),
            "child_runs": [
                run.model_dump(mode="json", exclude_none=True)
                for run in collected.traced_runs if run.id != run_id
            ],
        }
        if client:
            client.flush()
            # Run ingestion is asynchronous even after the client flushes its queue.
            for delay in (1, 2, 4, 8, 0):
                try:
                    saved_run = client.read_run(run_id)
                    result[label]["share_url"] = client.share_run(
                        run_id, session_id=saved_run.session_id, trace_id=saved_run.trace_id,
                    )
                    break
                except LangSmithNotFoundError:
                    if not delay:
                        raise
                    sleep(delay)
    return result


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, default=datetime.now(IST).date() + timedelta(days=1))
    parser.add_argument("--persist", action="store_true", help="Save to PostgreSQL and MongoDB.")
    parser.add_argument("--hosted-model", action="store_true", help="Use OpenAI via LangChain.")
    parser.add_argument("--share-traces", action="store_true", help="Upload and share two traces in LangSmith.")
    parser.add_argument("--interactive", action="store_true", help="Enter keypad and text for the first mock caller.")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence")
    args = parser.parse_args()
    if args.hosted_model and not os.getenv("OPENAI_API_KEY"):
        parser.error("--hosted-model requires OPENAI_API_KEY in the environment or .env")
    if args.share_traces and not os.getenv("LANGSMITH_API_KEY"):
        parser.error("--share-traces requires LANGSMITH_API_KEY in the environment or .env")

    fixture = json.loads((DATA / "scenario.json").read_text(encoding="utf-8"))
    if args.interactive:
        visit = fixture["visits"][0]
        print(IVR)
        visit["key"] = input("Key (blank simulates no answer): ").strip() or None
        if visit["key"] in ("1", "3"):
            print(FOLLOWUP)
            print("Enter one reply per line. A blank line ends the reply.")
            while reply := input("> ").strip():
                visit["replies"].append(reply)
    with tracing_context(enabled=False):
        calls, schedule, remaining = replay(fixture, hosted=args.hosted_model)
    args.output.mkdir(parents=True, exist_ok=True)
    write_json(args.output / "scenario-results.json", {
        "service_date": args.date,
        "calls": audit_documents(args.date, calls),
        "schedule": schedule,
        "remaining_waiting_list": remaining,
    })
    for call in calls:
        print(f"{call['visit']['id']}  {call['decision']['action']:<22}  {call['decision']['reason']}")
    if args.interactive:
        print(json.dumps(audit_documents(args.date, calls[:1])[0], ensure_ascii=False, indent=2))
    traces = trace_pair(fixture, args.share_traces)
    for label, trace in traces.items():
        write_json(args.output / f"trace-{label}.json", trace)
        if "share_url" in trace:
            print(f"{label.title()}  {trace['share_url']}")
    if args.persist:
        database = persist(args.date, fixture, calls, schedule)
        write_json(args.output / "database-results.json", database)
        print(f"PostgreSQL returned {len(database['sql_schedule'])} schedule rows. "
              f"MongoDB returned {len(database['mongo_handoffs'])} open handoffs.")


if __name__ == "__main__":
    main()
