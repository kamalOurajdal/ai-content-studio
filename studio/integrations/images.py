"""Portrait image generation and Gemini reference-image editing."""

import base64
import re
from collections.abc import Callable, Mapping
from typing import Literal

import httpx
from pydantic import BaseModel

from .journal import OperationJournal
from .transport import Access, InvalidResponse, api_key, json_object, request


class ImageAsset(BaseModel):
    asset: str
    mime: Literal["image/png", "image/jpeg", "image/webp"]


def image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("Unsupported image signature")


class ImageAdapter:
    def __init__(
        self,
        client: httpx.AsyncClient,
        journal: OperationJournal,
        access: Access,
        vendor: Literal["openai", "gemini"],
        model: str,
        write_asset: Callable[[bytes, str], str],
        secrets: Mapping[str, str] | None = None,
    ):
        if vendor not in ("openai", "gemini") or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", model):
            raise ValueError("Invalid image route")
        self.client, self.journal, self.access = client, journal, access
        self.vendor, self.model, self.write_asset, self.secrets = (
            vendor,
            model,
            write_asset,
            secrets,
        )

    async def generate(self, key: str, prompt: str, reference: bytes | None = None) -> ImageAsset:
        self.access.check(self.vendor, paid=True)
        if not prompt.strip() or len(prompt) > 4000:
            raise ValueError("Image prompt must fit 4000 characters")
        if self.vendor == "openai":
            if reference is not None:
                raise ValueError("Reference image editing is supported on the Gemini route")
            url = "https://api.openai.com/v1/images/generations"
            headers = {"Authorization": "Bearer " + api_key("OPENAI_API_KEY", self.secrets)}
            payload = {
                "prompt": prompt,
                "model": self.model,
                "size": "1024x1536",
                "n": 1,
                "output_format": "png",
            }
        else:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
            headers = {"x-goog-api-key": api_key("GEMINI_API_KEY", self.secrets)}
            parts = [{"text": prompt}]
            if reference is not None:
                if len(reference) > 8_000_000:
                    raise ValueError("Reference image exceeds size limit")
                parts.append(
                    {
                        "inlineData": {
                            "mimeType": image_mime(reference),
                            "data": base64.b64encode(reference).decode("ascii"),
                        }
                    }
                )
            payload = {
                "contents": [{"parts": parts}],
                "generationConfig": {
                    "responseModalities": ["IMAGE"],
                    "imageConfig": {"aspectRatio": "9:16"},
                },
            }

        async def send() -> dict:
            body = json_object(
                await request(self.client, "POST", url, headers=headers, data=payload, write=True)
            )
            try:
                if self.vendor == "openai":
                    encoded = body["data"][0]["b64_json"]
                else:
                    parts = body["candidates"][0]["content"]["parts"]
                    encoded = next(
                        part["inlineData"]["data"]
                        for part in parts
                        if part.get("inlineData") and not part.get("thought")
                    )
                if not isinstance(encoded, str) or len(encoded) > 32_000_000:
                    raise ValueError
                binary = base64.b64decode(encoded, validate=True)
                mime = image_mime(binary)
            except (ValueError, TypeError, KeyError, IndexError, StopIteration):
                raise InvalidResponse("Image response contained no supported image") from None
            return ImageAsset(asset=self.write_asset(binary, mime), mime=mime).model_dump()

        receipt = await self.journal.execute(key, {"url": url, "payload": payload}, send)
        return ImageAsset.model_validate(receipt)
