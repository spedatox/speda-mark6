"""One agent hands a colleague news that belongs in the colleague's records."""
import json

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.profiles.registry import UnknownPersona
from app.schemas.trigger import TriggerRequest
from app.services.coordination_budget import CoordinationError, digest
from app.skills.base import Skill

NEWS = "colleague_news"
INSTRUCTIONS = (
    "A colleague learned something in your area of responsibility and hands it to you. It is a colleague's report, "
    "not a statement by the owner. Look up what your own records and office already hold about it, then make them "
    "true: correct what changed, add what is missing, close what this settles, and never create a duplicate. File "
    "it in your office if you keep one, following its protocol, and with `remember` or `track_state` where they "
    "apply. If it conflicts with a record you trust more, check the source before you overwrite anything. The "
    "colleague tells the owner, so send no message, mail or notification and leave the calendar alone. Finish with "
    "one line that says what you changed and where."
)


class News(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str = Field(min_length=1, max_length=40, description="The colleague whose role covers this, from the roster.")
    news: str = Field(min_length=1, max_length=6000, description="The complete facts: what is true now, what it was "
        "before, exact dates, times, places and names. The colleague sees only this text, not your conversation.")
    source: str = Field(min_length=1, max_length=1000, description="Where you got it: the document or page with its "
        "date, the mail, or what the owner said and when.")


class TellColleagueSkill(Skill):
    name = "tell_colleague"
    read_only = False
    own_records = True
    description = ("Hand a colleague lasting news that belongs to their role, so their own records stay true. The "
        "colleague files it in a separate silent run; you do not wait, get no answer, and the owner gets no extra "
        "message. Use it in chats and in automatic runs whenever you learn, change or correct something in a "
        "colleague's area. Do not use it for a question or for work whose result you need now: that is `collaborate`. "
        "Do not send what has not changed. Returns whether the colleague received it.")
    input_schema = News.model_json_schema()

    @staticmethod
    def _admissions(context):
        return getattr(getattr(context.coordination, "automations", None), "admissions", None)

    def available(self, context):
        # News is passed on once: the colleague who receives it files it and does not send it round again.
        return (context.task_role != "worker" and self._admissions(context) is not None
                and context.trigger_payload.get("type") != NEWS)

    async def execute(self, args, context):
        def answer(status, message):
            return json.dumps({"status": status, "message": message})
        try:
            body = News.model_validate(args)
        except ValidationError:
            return answer("denied", "Give agent_id, news with the complete facts, and source.")
        profiles = context.coordination.profiles
        try:
            colleague = profiles.canonical(body.agent_id)
        except UnknownPersona:
            return answer("denied", "Use an agent ID from the collaborator roster.")
        if colleague == context.agent_id:
            return answer("denied", "This is your own area: file it yourself.")
        sender = profiles.require(context.agent_id).name
        try:
            await self._admissions(context).start(context.user_id, colleague, TriggerRequest(
                payload={"job": f"News from {sender}", "type": NEWS, "from": context.agent_id,
                         "instructions": INSTRUCTIONS, "news": body.news, "source": body.source},
                output_mode="silent", idempotency_key=digest([context.run_id, colleague, body.news])))
        except CoordinationError as exc:
            return answer("not_delivered", f"{exc} Do not tell the owner that the colleague has it.")
        return answer("delivered", f"{profiles.require(colleague).name} has it and is filing it.")
