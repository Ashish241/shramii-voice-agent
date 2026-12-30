db.getSiblingDB("repair").call_audits.find(
    { "handoff.status": "open" },
    { _id: 1, "handoff.visit_id": 1, "handoff.priority": 1, "handoff.reason": 1 }
).sort({ "handoff.priority": -1, "handoff.visit_id": 1 });
