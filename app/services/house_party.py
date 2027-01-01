"""HOUSE PARTY PROTOCOL: the whole roster on one objective, in one Speda-led room.

Rebuilt on the Coordinator. The original ran its own dispatch queue; collaboration now
happens in rooms, so engaging the protocol changes how the war room runs a round:

  * every colleague is summoned into the room, whoever was dismissed before;
  * colleagues asked in the same wave speak side by side instead of one after another;
  * a round has room for all of them, several waves deep, and time to finish;
  * the lead is told to plan, split and conclude, and the others that the mission
    outranks their usual specialty.

It never changes who may do what. Tool permissions, owner approvals, the owner's money
limits and the pause switch are exactly the ones a normal round has. The mode is pinned to
the run when the owner's message is admitted, so standing down never strands work midway.
"""
from sqlalchemy import select

from app.core import runtime_state
from app.models.coordination import CoordinationRun
from app.models.session import Session

ROOM = "warroom"
CONTRIBUTIONS = 32       # Eight personas, their returns, and further waves.
TIME_FACTOR = 6          # Applied to the owner's normal per-run time limit, when one is set.


async def mode(db, room, origin, spending):
    """What to pin on a run admitted now, or None outside an engaged war room."""
    state = runtime_state.get_house_party_state()
    if origin != "user" or not state["engaged"]:
        return None
    session = await db.get(Session, room.session_id)
    if session is None or session.agent_id != ROOM:
        return None
    started = await db.scalar(select(CoordinationRun.id).where(
        CoordinationRun.room_id == room.id,
        CoordinationRun.policy["house_party"]["engaged_at"].as_string() == state["engaged_at"]).limit(1))
    # Half the owner's call slots speak; the rest stay free for the workers they start.
    return {"objective": state["objective"], "engaged_at": state["engaged_at"],
            "width": max(2, min(6, spending.concurrent_calls // 2)), "summon": started is None}


def expand(run, party, spending):
    """Size the run for the whole roster. Money, daily allowances and the pause stay the owner's."""
    import time
    limits = spending.run
    seconds = min(86400, limits.seconds * TIME_FACTOR)
    run.limits = {**run.limits, "run": {**run.limits["run"],
        "contributions": max(limits.contributions, CONTRIBUTIONS), "seconds": seconds,
        "concurrency": max(limits.concurrency, min(8, spending.concurrent_calls))}}
    run.deadline = time.time() + seconds if seconds and spending.enforce_limits else 0
    run.policy = {**run.policy, "house_party": {key: party[key] for key in ("objective", "engaged_at", "width")}}


def conduct(party, *, leading):
    """The rules of this round, for one speaker's turn context."""
    objective = party.get("objective")
    text = ("HOUSE PARTY PROTOCOL IS ENGAGED. The owner authorised the full roster on a high-stakes objective"
            + (f": {objective}" if objective else ".") + "\n")
    if leading:
        return text + (
            "You are the mission commander. State the objective and a short plan, then split the work: in this one "
            "contribution, call collaborate(action=address) once for each colleague you need, each with a concrete, "
            "self-contained assignment and what a finished answer contains. Colleagues you ask together work at the same "
            "time, and you get their answers together; ask in sequence only when one answer truly depends on another. "
            "Use everyone who can move the objective, not everyone for show. When answers return, resolve "
            "contradictions, send a further wave for real gaps, and end with one conclusion for the owner: what is "
            "established, what is not, and the decision or next action. Authorisation covers the effort, not the "
            "actions: anything that needs the owner's approval in a normal room still needs it here.")
    return text + (
        "You are on station. Take the assignment you were given even when it is outside your usual specialty, using "
        "the tools you have. Answer the commander with findings, evidence and what you could not establish. Colleagues "
        "may be working beside you, so do not wait for them or repeat their part. Your permissions are unchanged.")
