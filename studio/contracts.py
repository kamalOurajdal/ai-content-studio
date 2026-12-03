from typing import Annotated, Literal
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)]
Key = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,80}$")]
Platform = Literal["youtube", "tiktok", "instagram", "facebook"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Create(Model):
    idea: Annotated[str, StringConstraints(min_length=4, max_length=1200)]
    channel_id: Key = "observatory"
    profile: Literal["economy", "balanced", "premium", "custom"] = "balanced"
    content_type: Literal["fiction", "educational", "factual", "speculative"] = "fiction"
    duration_seconds: int = Field(75, ge=65, le=90)
    budget_usd: float = Field(1, ge=0, le=1000, allow_inf_nan=False)
    topic_id: Key | None = None


class Version(Model):
    version: int = Field(ge=1)
    reason: str = Field("", max_length=1000)


class Scene(Model):
    id: Key
    title: str = Field(min_length=1, max_length=120)
    narration: Text
    variant: str = Field(default="orbit", pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    seed: int = Field(ge=0, le=2147483647)


class Edit(Version):
    scenes: list[Scene] = Field(min_length=1, max_length=20)

    @field_validator("scenes")
    @classmethod
    def unique_ids(cls, v):
        if len({s.id for s in v}) != len(v):
            raise ValueError("Scene IDs must be unique")
        return v


class Schedule(Version):
    platform: Platform
    scheduled_at: AwareDatetime


class Channel(Model):
    name: str = Field(min_length=2, max_length=100)
    niche: str = Field(min_length=2, max_length=100)
    timezone: str = "America/New_York"
    language: str = Field("en-US", pattern=r"^[a-z]{2}(-[A-Z]{2})?$")
    mode: Literal["manual", "semi-automatic", "automatic"] = "manual"
    automatic_publishing: Literal[False] = False

    @field_validator("timezone")
    @classmethod
    def timezone_exists(cls, v):
        try:
            ZoneInfo(v)
        except ZoneInfoNotFoundError as e:
            raise ValueError("Unknown IANA timezone") from e
        return v


class ProjectOut(BaseModel):
    id: str
    channel_id: str
    title: str
    idea: str
    version: int
    status: str
    profile: str
    content_type: str
    duration_seconds: int
    budget_usd: float
    created_at: str
    updated_at: str
    error: str | None = None
    topic_id: str | None = None


class EventOut(BaseModel):
    status: str
    message: str
    version: int
    created_at: str


class ProjectDetail(ProjectOut):
    scenes: list[Scene]
    quality: dict | None
    research: dict
    events: list[EventOut]
    assets: dict[str, str]
