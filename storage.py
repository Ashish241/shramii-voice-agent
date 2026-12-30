"""PostgreSQL owns reservations. MongoDB receives replayable audit projections."""

import os
from datetime import date
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pymongo import MongoClient

DB = Path(__file__).parent / "database"
POSTGRES = "postgresql://repair:repair@127.0.0.1:5434/repair"
MONGO = "mongodb://127.0.0.1:27018"


def audit_documents(day: date, calls: list[dict]) -> list[dict]:
    return [{
        "_id": f"{day}:{call['visit']['id']}",
        "service_date": str(day),
        "visit_id": call["visit"]["id"],
        "customer_id": call["visit"]["customer"],
        "call_outcome": call["outcome"],
        "transcript": call["transcript"],
        "details": call.get("details"),
        "faq_answers": call.get("answers", []),
        "decision": call["decision"],
        "handoff": call.get("handoff"),
        "graph_nodes": call["nodes"],
    } for call in calls]


def persist(day: date, fixture: dict, calls: list[dict], schedule: list[dict]) -> dict:
    documents = audit_documents(day, calls)
    with psycopg.connect(os.getenv("POSTGRES_DSN") or POSTGRES, connect_timeout=5,
                         row_factory=dict_row) as pg:
        with pg.transaction(), pg.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(60241, 0)")
            cursor.execute((DB / "schema.sql").read_text(encoding="utf-8"))
            cursor.executemany(
                "INSERT INTO technicians VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [(item["id"], item["name"]) for item in fixture["technicians"]],
            )
            cursor.executemany(
                "INSERT INTO customers (customer_id) VALUES (%s) ON CONFLICT DO NOTHING",
                [(item["customer"],) for item in fixture["visits"] + fixture["waiting"]],
            )
            cursor.executemany(
                "INSERT INTO visits VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                [(day, item["id"], item["customer"], item["technician"], item["slot"])
                 for item in fixture["visits"]],
            )
            cursor.executemany(
                "INSERT INTO waiting_list VALUES (%s, %s, %s, %s, %s::time[], %s) ON CONFLICT DO NOTHING",
                [(day, item["id"], item["customer"], item["rank"], item["slots"], item["preapproved"])
                 for item in fixture["waiting"]],
            )
            for call in calls:
                visit, decision = call["visit"], call["decision"]
                cursor.execute(
                    """INSERT INTO call_responses VALUES (%s, %s, %s, %s, %s, %s)
                       ON CONFLICT (service_date, visit_id) DO UPDATE SET
                       keypad_value = excluded.keypad_value, outcome = excluded.outcome,
                       action = excluded.action, reason = excluded.reason""",
                    (day, visit["id"], visit["key"], call["outcome"], decision["action"], decision["reason"]),
                )
                if decision["suppress_calls"]:
                    cursor.execute("UPDATE customers SET do_not_call = true WHERE customer_id = %s",
                                   (visit["customer"],))
            cursor.execute("DELETE FROM final_schedule WHERE service_date = %s", (day,))
            cursor.executemany(
                "INSERT INTO final_schedule VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [(day, item["technician"], item["slot"], item["customer"], item.get("visit_id"),
                  item.get("waiting_id"), item["status"], item["reason"]) for item in schedule],
            )
            cursor.executemany(
                """INSERT INTO audit_outbox (event_id, service_date, payload) VALUES (%s, %s, %s)
                   ON CONFLICT (event_id) DO UPDATE SET payload = excluded.payload, delivered_at = NULL""",
                [(doc["_id"], day, Jsonb(doc)) for doc in documents],
            )
            query = (DB / "tomorrows_schedule.sql").read_text(encoding="utf-8")
            cursor.execute(query.replace("(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Kolkata')::date + 1", "%s"), (day,))
            sql_rows = cursor.fetchall()

        with MongoClient(os.getenv("MONGO_URI") or MONGO, serverSelectionTimeoutMS=5000) as mongo:
            audits = mongo.repair.call_audits
            audits.create_index([("handoff.status", 1), ("handoff.priority", -1), ("visit_id", 1)])
            # Keep the publisher lock until Mongo writes and the PostgreSQL delivery marks finish.
            # A retry can safely replace the same Mongo _id if either database fails partway through.
            with pg.transaction(), pg.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(60241, 0)")
                cursor.execute("SELECT event_id, payload FROM audit_outbox WHERE delivered_at IS NULL ORDER BY event_id")
                for row in cursor.fetchall():
                    audits.replace_one({"_id": row["event_id"]}, row["payload"], upsert=True)
                    cursor.execute("UPDATE audit_outbox SET delivered_at = now() WHERE event_id = %s",
                                   (row["event_id"],))
            case_filter = {"service_date": str(day), "handoff.status": "open"}
            mongo_handoffs = list(audits.find(case_filter, {"handoff": 1}).sort("visit_id", 1))
            saved_document = audits.find_one({"_id": f"{day}:V06"})
    return {"sql_schedule": sql_rows, "mongo_handoffs": mongo_handoffs, "mongo_document": saved_document}
