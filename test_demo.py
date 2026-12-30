import json
import unittest

from agent import build_graph
from demo import replay, run_call
from extraction import DATA, Details, local_details

FIXTURE = json.loads((DATA / "scenario.json").read_text(encoding="utf-8"))


class AssignmentCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calls, cls.schedule, cls.remaining = replay(FIXTURE)

    def test_required_cases(self):
        required = [
            ("invalid_key", "held", "normal"),
            ("unreachable", "held", "normal"),
            ("availability_conflict", "released", "normal"),
            ("unclear_time", "held", "normal"),
            ("slot_full", "held", "normal"),
            ("urgent_handoff", "released", "urgent"),
            ("faq_gap", "held", "normal"),
            ("do_not_call", "held", "normal"),
        ]
        for call, (action, status, priority) in zip(self.calls, required):
            with self.subTest(visit=call["visit"]["id"]):
                self.assertEqual(call["decision"]["action"], action)
                self.assertEqual(call["decision"]["status"], status)
                self.assertEqual(call["handoff"]["priority"], priority)
                self.assertTrue(call["decision"]["reason"])
        self.assertEqual(self.calls[0]["visit"]["key"], "7")
        self.assertIsNone(self.calls[1]["visit"]["key"])
        self.assertTrue(self.calls[7]["decision"]["suppress_calls"])
        self.assertIsNone(self.calls[6]["answers"][0]["source"])

    def test_expected_schedule(self):
        reservations = {(row["technician"], row["slot"]) for row in self.schedule}
        self.assertEqual(len(reservations), len(self.schedule))
        self.assertEqual(len(self.schedule), 10)
        self.assertEqual([item["id"] for item in self.remaining], ["W03", "W04"])
        self.assertEqual(self.calls[8]["details"]["preferred_slot"], "16:00")
        self.assertEqual(self.calls[8]["details"]["language"], "hi")
        self.assertEqual(self.calls[9]["answers"][0]["source"], "inspection-fee")
        self.assertEqual({row["waiting_id"] for row in self.schedule if row["status"] == "waitlist"},
                         {"W01", "W02"})

    def test_cancel_and_move(self):
        graph = build_graph()
        original = FIXTURE["visits"][-1]
        cancelled = run_call(graph, dict(original, key="2", replies=[]), [], ["T1", "T2", "T3"])
        moved = run_call(
            graph,
            dict(original, key="3", replies=["Dryer won't start; near the post office; 14:00"]),
            [],
            ["T1", "T2", "T3"],
        )
        self.assertEqual(cancelled["decision"]["status"], "released")
        self.assertEqual(moved["decision"]["action"], "moved")
        self.assertEqual(moved["decision"]["slot"], "14:00")

    def test_training_labels(self):
        lines = (DATA / "training.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 10)
        for line in lines:
            record = json.loads(line)
            with self.subTest(reply=record["input"]):
                self.assertEqual(local_details(record["input"]), Details.model_validate(record["output"]))


if __name__ == "__main__":
    unittest.main()
