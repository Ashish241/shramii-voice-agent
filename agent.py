"""One LangGraph call per visit. The decision node receives a schedule snapshot."""

from dataclasses import asdict, dataclass
from typing import TypedDict

from langchain_core.runnables.config import RunnableConfig
from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph

from extraction import Details, KnowledgeBase, detail_chain, is_question, local_details

IVR = "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
FOLLOWUP = ("Please tell me the appliance problem, a nearby landmark, and your preferred time "
            "(10:00, 12:00, 14:00, or 16:00). हिंदी या English में जवाब दें।")


class Visit(TypedDict):
    id: str
    customer: str
    technician: str
    slot: str
    key: str | None
    replies: list[str]


class Entry(TypedDict):
    visit_id: str
    customer: str
    technician: str
    slot: str
    status: str


class CallState(TypedDict, total=False):
    visit: Visit
    schedule: list[Entry]
    technicians: list[str]
    suppressed: bool
    outcome: str
    transcript: list[dict]
    answers: list[dict]
    details: dict
    detail_error: str
    decision: dict
    handoff: dict


def message(speaker: str, text: str) -> dict:
    return {"speaker": speaker, "text": text}


def calling(state: CallState) -> dict:
    visit = state["visit"]
    key = visit["key"]
    responses = {
        "1": ("confirm", "Thanks. Let's confirm the visit details."),
        "2": ("cancel", "Your visit has been cancelled."),
        "3": ("reschedule", "I can check a different time."),
        None: ("no_answer", "No answer. A dispatcher will review the visit."),
    }
    if state.get("suppressed"):
        return {"outcome": "suppressed", "transcript": [message("system", "Outbound call suppressed.")]}
    outcome, response = responses.get(key, ("wrong_key", "That key is invalid. A dispatcher will review the visit."))
    return {"outcome": outcome, "transcript": [
        message("agent", IVR),
        message("system", "No answer") if key is None else message("customer", f"Pressed {key}"),
        message("system" if key is None else "agent", response),
    ]}


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    status: str = "held"
    human: bool = True
    priority: str = "normal"
    technician: str | None = None
    slot: str | None = None
    suppress_calls: bool = False


def decision_for(state: CallState) -> Decision:
    visit = state["visit"]
    outcome = state["outcome"]
    if outcome == "cancel":
        return Decision("cancelled", "Customer selected cancellation.", "released", False)
    if outcome == "wrong_key":
        return Decision("invalid_key", "The supplied key is outside the supported 1–3 menu.")
    if outcome == "no_answer":
        return Decision("unreachable", "There was no answer, so the visit is unconfirmed.")
    if outcome == "suppressed":
        return Decision("contact_suppressed", "Customer previously opted out of automated calls.",
                        suppress_calls=True)
    details = Details.model_validate(state["details"])
    if details.urgent:
        return Decision("urgent_handoff", "Customer reported a potential appliance hazard.",
                        "released", priority="urgent", suppress_calls=details.do_not_call)
    if details.do_not_call:
        return Decision("do_not_call", "Customer opted out. Review the visit without an automated callback.",
                        suppress_calls=True)
    if details.unavailable:
        return Decision("availability_conflict", "Customer says they will be away, overriding the keypad response.",
                        "released")
    if any(answer["source"] is None for answer in state["answers"]):
        return Decision("faq_gap", "The customer's question has no matching FAQ or price entry.")
    if "detail_error" in state:
        return Decision("extraction_error", "Structured extraction failed and needs manual review.")
    if details.vague_time:
        return Decision("unclear_time", "Customer did not provide one exact offered time.")
    if not details.preferred_slot or not details.problem or not details.landmark:
        return Decision("missing_details", "An appliance problem, landmark or exact offered time is missing.")
    slot = details.preferred_slot
    if slot == visit["slot"]:
        return Decision("confirmed", "Customer provided all details and selected the existing time.",
                        "scheduled", False, technician=visit["technician"], slot=slot)
    taken = {item["technician"] for item in state["schedule"] if item["slot"] == slot}
    preferred_order = list(dict.fromkeys([visit["technician"], *state["technicians"]]))
    technician = next((person for person in preferred_order if person not in taken), None)
    if not technician:
        return Decision("slot_full", f"All technicians are reserved at {slot}.")
    return Decision("moved", f"Customer requested {slot} and technician {technician} is available.",
                    "scheduled", False, technician=technician, slot=slot)


def decide(state: CallState) -> dict:
    decision = decision_for(state)
    reply = {
        "urgent_handoff": "Stop using the appliance if you can do so safely. I’m escalating this for urgent review.",
        "do_not_call": "Your preference is saved. We will stop automated calls.",
        "availability_conflict": "We have released tomorrow’s visit. A dispatcher will review rebooking.",
        "unclear_time": "I couldn’t identify one offered time. A dispatcher will review your visit.",
        "slot_full": "That time is full. A dispatcher will check alternatives.",
        "missing_details": "A dispatcher will follow up on the missing details.",
        "extraction_error": "A dispatcher will review the details you provided.",
        "confirmed": f"Your visit is confirmed for {decision.slot}.",
        "moved": f"Your visit is now booked for {decision.slot}.",
    }.get(decision.action)
    transcript = list(state["transcript"])
    if reply:
        transcript.append(message("agent", reply))
    return {"decision": asdict(decision), "transcript": transcript}


def human_handoff(state: CallState) -> dict:
    decision = state["decision"]
    return {"handoff": {
        "visit_id": state["visit"]["id"],
        "customer_id": state["visit"]["customer"],
        "queue": "repair-dispatch",
        "status": "open",
        "priority": decision["priority"],
        "reason": decision["reason"],
        "suppress_calls": decision["suppress_calls"],
    }}


def simulated_outage(_):
    raise RuntimeError("Simulated extraction service outage")


def build_graph(hosted: bool = False, fail_extraction: bool = False):
    knowledge = KnowledgeBase()
    extract = (RunnableLambda(simulated_outage).with_config(run_name="Simulated extraction outage")
               if fail_extraction else detail_chain(hosted))

    def collect(state: CallState, config: RunnableConfig) -> dict:
        transcript = [*state["transcript"], message("agent", FOLLOWUP)]
        statements = []
        answers = []
        for reply in state["visit"]["replies"]:
            transcript.append(message("customer", reply))
            flags = local_details(reply)
            if flags.urgent or flags.unavailable or flags.do_not_call or not is_question(reply):
                statements.append(reply)
            else:
                answer = knowledge.answer(reply, config)
                answers.append(answer)
                transcript.append(message("agent", answer["answer"]))
        text = "\n".join(statements)
        signals = local_details(text)
        try:
            parsed = extract.invoke({"reply": text}, config=config) if text else signals
        except Exception as exc:
            return {"transcript": transcript, "answers": answers, "details": signals.model_dump(),
                    "detail_error": type(exc).__name__}
        # Explicit safety and contact signals win over a model's interpretation.
        parsed = parsed.model_copy(update={
            "urgent": parsed.urgent or signals.urgent,
            "do_not_call": parsed.do_not_call or signals.do_not_call,
            "unavailable": parsed.unavailable or signals.unavailable,
            "vague_time": parsed.vague_time or signals.vague_time,
        })
        return {"transcript": transcript, "answers": answers, "details": parsed.model_dump()}

    graph = StateGraph(CallState)
    graph.add_node("calling", calling)
    graph.add_node("detail", collect)
    graph.add_node("decision", decide)
    graph.add_node("human_handoff", human_handoff)
    graph.add_edge(START, "calling")
    graph.add_conditional_edges("calling", lambda s: s["outcome"] in ("confirm", "reschedule"),
                                {True: "detail", False: "decision"})
    graph.add_edge("detail", "decision")
    graph.add_conditional_edges("decision", lambda s: s["decision"]["human"],
                                {True: "human_handoff", False: END})
    graph.add_edge("human_handoff", END)
    return graph.compile()
