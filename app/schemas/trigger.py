from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator


class TriggerRequest(BaseModel):
    payload: dict
    output_mode: Literal["push", "silent"]
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=64, pattern=r'^[\w-]+$')

    @field_validator('payload')
    @classmethod
    def bounded(cls, value):
        import json
        if len(json.dumps(value, ensure_ascii=False).encode()) > 24000:
            raise ValueError('Automation payload exceeds 24 KiB')
        return value


class SparkStorageReport(BaseModel):
    """What Orion Spark's own cleanup left: still less free space than its target."""
    free_percent: float = Field(ge=0, le=100)
    target_percent: float = Field(gt=0, lt=100)
    actions: list[Annotated[str, Field(max_length=2000)]] = Field(default_factory=list, max_length=10)


class TriggerResponse(BaseModel):
    accepted: bool
    request_id: str
    run_id: str | None = None
