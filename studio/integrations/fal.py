"""Schema-reviewed fal routes for one original portrait image or motion clip."""

import hashlib
from collections.abc import Mapping
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .journal import OperationJournal
from .transport import Access, InvalidResponse, api_key, json_object, request

MODELS = {
    "flux": "fal-ai/flux/schnell",
    "veo": "fal-ai/veo3.1/fast",
    "seedance": "fal-ai/bytedance/seedance/v1/pro/text-to-video",
    "wan": "fal-ai/wan/v2.2-a14b/text-to-video",
    "kling": "fal-ai/kling-video/v2.5-turbo/pro/image-to-video",
}


class SceneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    family: Literal["flux", "veo", "seedance", "wan", "kling"]
    prompt: Annotated[str, Field(min_length=1, max_length=2000)]
    seconds: int | None = Field(default=None, ge=2, le=12)
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647)
    first_frame: str | None = None
    last_frame: str | None = None
    native_audio: bool = False

    def payload(self, media_hosts: frozenset[str]) -> dict:
        if self.family != "kling" and (self.first_frame or self.last_frame):
            raise ValueError("Image conditioning requires the Kling route")
        if self.native_audio and self.family != "veo":
            raise ValueError("Native audio requires the Veo route")
        data = {"prompt": self.prompt}
        if self.seed is not None:
            if self.family == "kling":
                raise ValueError(
                    "The selected Kling endpoint does not expose seed control"
                )
            data["seed"] = self.seed
        if self.family == "flux":
            if self.seconds is not None:
                raise ValueError("Duration applies to motion clips")
            return {
                **data,
                "image_size": "portrait_16_9",
                "num_images": 1,
                "enable_safety_checker": True,
            }
        if self.seconds is None:
            raise ValueError("An explicit duration is required")
        if self.family == "kling":
            if not self.first_frame or self.seconds not in (5, 10):
                raise ValueError(
                    "Kling requires a first frame and a 5 or 10 second duration"
                )
            data.update(
                image_url=hosted_asset(self.first_frame, media_hosts),
                duration=str(self.seconds),
            )
            if self.last_frame:
                data["tail_image_url"] = hosted_asset(self.last_frame, media_hosts)
            return data
        data["aspect_ratio"] = "9:16"
        if self.family == "veo":
            if self.seconds not in (4, 6, 8):
                raise ValueError("Veo supports 4, 6 or 8 seconds")
            return {
                **data,
                "duration": f"{self.seconds}s",
                "resolution": "720p",
                "generate_audio": self.native_audio,
                "auto_fix": False,
            }
        if self.family == "seedance":
            return {
                **data,
                "duration": str(self.seconds),
                "resolution": "720p",
                "enable_safety_checker": True,
            }
        if self.seconds > 10:
            raise ValueError("Wan route supports up to 10 seconds at 16 fps")
        return {
            **data,
            "num_frames": self.seconds * 16 + 1,
            "frames_per_second": 16,
            "resolution": "720p",
            "num_interpolated_frames": 0,
            "enable_safety_checker": True,
            "enable_output_safety_checker": True,
        }


def hosted_asset(url: str, allowed_hosts: frozenset[str]) -> str:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in allowed_hosts
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
        or parsed.fragment
    ):
        raise ValueError("Asset must use an authorized HTTPS media host")
    return url


class FalHandle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    family: Literal["flux", "veo", "seedance", "wan", "kling"]
    request_id: UUID

    @property
    def url(self) -> str:
        app = "/".join(MODELS[self.family].split("/")[:2])
        return f"https://queue.fal.run/{app}/requests/{self.request_id}"


class FalQueue:
    def __init__(
        self,
        client: httpx.AsyncClient,
        journal: OperationJournal,
        access: Access,
        media_hosts: frozenset[str] = frozenset(),
        secrets: Mapping[str, str] | None = None,
    ):
        self.client, self.journal, self.access = client, journal, access
        self.media_hosts, self.secrets = media_hosts, secrets

    def _headers(self, *, paid: bool = False) -> dict:
        self.access.check("fal", paid=paid)
        return {"Authorization": "Key " + api_key("FAL_KEY", self.secrets)}

    async def submit(self, key: str, scene: SceneRequest) -> FalHandle:
        payload = scene.payload(self.media_hosts)
        headers = self._headers(paid=True)
        headers["X-App-Fal-Disable-Fallback"] = "true"
        headers["X-Fal-Tags"] = "studio_op=" + hashlib.sha256(key.encode()).hexdigest()
        url = "https://queue.fal.run/" + MODELS[scene.family]

        async def send() -> dict:
            body = json_object(
                await request(
                    self.client, "POST", url, headers=headers, data=payload, write=True
                )
            )
            try:
                return FalHandle(
                    family=scene.family, request_id=body["request_id"]
                ).model_dump(mode="json")
            except (KeyError, ValueError):
                raise InvalidResponse(
                    "Generation accepted without a valid request ID"
                ) from None

        receipt = await self.journal.execute(
            key, {"url": url, "payload": payload}, send
        )
        return FalHandle.model_validate(receipt)

    async def status(self, handle: FalHandle) -> str:
        body = json_object(
            await request(
                self.client, "GET", handle.url + "/status", headers=self._headers()
            )
        )
        if body.get("status") not in ("IN_QUEUE", "IN_PROGRESS", "COMPLETED"):
            raise InvalidResponse("Unexpected queue status")
        return body["status"]

    async def result(self, handle: FalHandle) -> dict:
        return json_object(
            await request(self.client, "GET", handle.url, headers=self._headers())
        )

    async def cancel(self, handle: FalHandle) -> None:
        await request(
            self.client,
            "PUT",
            handle.url + "/cancel",
            headers=self._headers(),
            write=True,
        )
