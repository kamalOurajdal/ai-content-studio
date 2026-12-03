"""Timestamped premium speech, stored by the worker's supplied artifact writer."""

import base64
import math
import re
from collections.abc import Callable, Mapping
from typing import Annotated

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .journal import OperationJournal
from .transport import Access, InvalidResponse, api_key, json_object, request


class Dictionary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pronunciation_dictionary_id: str = Field(min_length=1)
    version_id: str = Field(min_length=1)


class VoiceProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    voice_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    model_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    speed: float = Field(default=1.0, ge=0.7, le=1.2)
    stability: float = Field(default=0.5, ge=0, le=1)
    similarity_boost: float = Field(default=0.75, ge=0, le=1)
    dictionaries: Annotated[list[Dictionary], Field(max_length=3)] = Field(default_factory=list)


class Word(BaseModel):
    text: str
    start: float
    end: float


class Narration(BaseModel):
    asset: str
    mime: str = "audio/mpeg"
    words: list[Word]
    characters: int


def aligned_words(text: str, alignment: dict) -> list[Word]:
    try:
        chars = alignment["characters"]
        starts = alignment["character_start_times_seconds"]
        ends = alignment["character_end_times_seconds"]
        if (
            "".join(chars) != text
            or any(len(c) != 1 for c in chars)
            or not len(chars) == len(starts) == len(ends)
        ):
            raise ValueError
        last_start = 0.0
        for start, end in zip(starts, ends, strict=True):
            if not (math.isfinite(start) and math.isfinite(end) and last_start <= start <= end):
                raise ValueError
            last_start = start
        return [
            Word(text=m.group(), start=starts[m.start()], end=ends[m.end() - 1])
            for m in re.finditer(r"\S+", text)
        ]
    except (TypeError, ValueError, KeyError):
        raise InvalidResponse("Narration alignment failed validation against the script") from None


class ElevenLabsVoice:
    def __init__(
        self,
        client: httpx.AsyncClient,
        journal: OperationJournal,
        access: Access,
        profile: VoiceProfile,
        write_asset: Callable[[bytes], str],
        secrets: Mapping[str, str] | None = None,
    ):
        self.client, self.journal, self.access = client, journal, access
        self.profile, self.write_asset, self.secrets = profile, write_asset, secrets

    async def narrate(self, key: str, text: str) -> Narration:
        self.access.check("elevenlabs", paid=True)
        if not text.strip() or len(text) > 2500:
            raise ValueError("Pass one narration segment of 1–2500 characters")
        headers = {"xi-api-key": api_key("ELEVENLABS_API_KEY", self.secrets)}
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{self.profile.voice_id}/with-timestamps"
        payload = {
            "model_id": self.profile.model_id,
            "text": text,
            "voice_settings": self.profile.model_dump(include={"speed", "stability", "similarity_boost"}),
            "pronunciation_dictionary_locators": [d.model_dump() for d in self.profile.dictionaries],
        }

        async def send() -> dict:
            body = json_object(
                await request(
                    self.client,
                    "POST",
                    url + "?output_format=mp3_44100_128",
                    headers=headers,
                    data=payload,
                    write=True,
                )
            )
            try:
                audio = base64.b64decode(body["audio_base64"], validate=True)
                if not audio:
                    raise ValueError
                words = aligned_words(text, body["alignment"])
            except (ValueError, TypeError, KeyError):
                raise InvalidResponse("Invalid audio or timing data") from None
            return Narration(asset=self.write_asset(audio), words=words, characters=len(text)).model_dump()

        receipt = await self.journal.execute(key, {"url": url, "payload": payload}, send)
        return Narration.model_validate(receipt)
