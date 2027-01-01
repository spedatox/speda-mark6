"""Ask the background model a question and get a JSON answer back.

Language is never interpreted here with word lists or patterns: whenever code
needs to know what a person or a page means, it asks the model. The answer is
JSON; a slow, broken or unparsable answer returns None, and each caller decides
what None means for it (fail open for advice, fail closed for anything risky).
"""
import asyncio
import json
import logging

logger = logging.getLogger(__name__)


def parse_json_object(text: str):
    """The first JSON object in a model reply (tolerates code fences and prose)."""
    raw = (text or "").strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def ask_json(client, *, system: str, payload, user_id: int, agent_id: str = "speda",
                   max_tokens: int = 600, timeout: float = 12, request_id: str | None = None,
                   purpose: str = "judgment", model: str | None = None,
                   role: str = "background", policy=None):
    """One model call whose reply must be a JSON object. None when unavailable."""
    if client is None:
        return None
    content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    try:
        async with asyncio.timeout(timeout):
            labels = {"purpose": purpose, "request_id": request_id}
            response = await client.create_message(
                model=model, system=system, messages=[{"role": "user", "content": content}],
                role=role, tools=[], max_tokens=max_tokens,
                user_id=user_id, agent_id=agent_id, usage=labels, **({"policy": policy} if policy is not None else {}))
    except Exception as exc:  # noqa: BLE001 — callers choose how to treat "no answer"
        logger.info("model_judge_unavailable", extra={"request_id": request_id, "purpose": purpose,
                                                      "error_type": type(exc).__name__,
                                                      "error_code": getattr(exc, "code", None),
                                                      "error": str(exc)[:300]})
        return None
    text = "\n".join(block.text for block in response.content
                     if getattr(block, "type", "") == "text" and getattr(block, "text", None))
    value = parse_json_object(text)
    if value is None:
        logger.info("model_judge_unparsable", extra={"request_id": request_id, "purpose": purpose})
    return value
