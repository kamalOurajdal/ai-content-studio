"""Structured generation with a uniform result and vendor token accounting."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Generic, Literal, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .journal import OperationJournal
from .transport import Access, InvalidResponse, api_key, json_object, request

Document = TypeVar("Document", bound=BaseModel)
Vendor = Literal["openai", "gemini", "anthropic", "ollama"]


@dataclass(frozen=True)
class Generation(Generic[Document]):
    document: Document
    input_tokens: int | None
    output_tokens: int | None


class LanguageAdapter:
    def __init__(
        self,
        client: httpx.AsyncClient,
        journal: OperationJournal,
        access: Access,
        vendor: Vendor,
        model: str,
        secrets: Mapping[str, str] | None = None,
    ):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", model):
            raise ValueError("Invalid language model identifier")
        self.client, self.journal, self.access = client, journal, access
        self.vendor, self.model, self.secrets = vendor, model, secrets

    def _payload(self, system: str, prompt: str, schema: dict, limit: int) -> tuple[str, dict, dict]:
        if self.vendor == "openai":
            return (
                "https://api.openai.com/v1/responses",
                {"Authorization": "Bearer " + api_key("OPENAI_API_KEY", self.secrets)},
                {
                    "model": self.model,
                    "instructions": system,
                    "input": prompt,
                    "store": False,
                    "max_output_tokens": limit,
                    "text": {
                        "format": {
                            "type": "json_schema",
                            "name": "studio_document",
                            "schema": schema,
                            "strict": True,
                        }
                    },
                },
            )
        if self.vendor == "gemini":
            return (
                f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                {"x-goog-api-key": api_key("GEMINI_API_KEY", self.secrets)},
                {
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "maxOutputTokens": limit,
                        "responseMimeType": "application/json",
                        "responseJsonSchema": schema,
                    },
                },
            )
        messages = [{"role": "user", "content": prompt}]
        if self.vendor == "anthropic":
            return (
                "https://api.anthropic.com/v1/messages",
                {
                    "x-api-key": api_key("ANTHROPIC_API_KEY", self.secrets),
                    "anthropic-version": "2023-06-01",
                },
                {
                    "model": self.model,
                    "system": system,
                    "messages": messages,
                    "max_tokens": limit,
                    "output_config": {"format": {"type": "json_schema", "schema": schema}},
                },
            )
        if self.vendor == "ollama" and "cloud" not in self.model.lower():
            return (
                "http://127.0.0.1:11434/api/chat",
                {},
                {
                    "model": self.model,
                    "stream": False,
                    "messages": [{"role": "system", "content": system}, *messages],
                    "format": schema,
                    "options": {"num_predict": limit},
                },
            )
        raise ValueError("Unsupported language backend or cloud-routed Ollama model")

    def _extract(self, result: dict) -> tuple[str, int | None, int | None]:
        usage = result.get("usage", {})
        if self.vendor == "openai":
            if result["status"] != "completed":
                raise InvalidResponse("Language generation incomplete")
            parts = [
                c["text"]
                for item in result["output"]
                if item["type"] == "message"
                for c in item["content"]
                if c["type"] == "output_text"
            ]
            return "".join(parts), usage.get("input_tokens"), usage.get("output_tokens")
        if self.vendor == "anthropic":
            if result["stop_reason"] != "end_turn":
                raise InvalidResponse("Language generation incomplete")
            return (
                "".join(c["text"] for c in result["content"] if c["type"] == "text"),
                usage.get("input_tokens"),
                usage.get("output_tokens"),
            )
        if self.vendor == "gemini":
            candidate = result["candidates"][0]
            if candidate["finishReason"] != "STOP":
                raise InvalidResponse("Language generation incomplete")
            usage = result.get("usageMetadata", {})
            return (
                "".join(
                    part["text"]
                    for part in candidate["content"]["parts"]
                    if "text" in part and not part.get("thought")
                ),
                usage.get("promptTokenCount"),
                usage.get("candidatesTokenCount"),
            )
        if not result["done"] or result.get("done_reason") == "length":
            raise InvalidResponse("Language generation incomplete")
        return (
            result["message"]["content"],
            result.get("prompt_eval_count"),
            result.get("eval_count"),
        )

    async def generate(
        self,
        key: str,
        *,
        system: str,
        prompt: str,
        output: type[Document],
        max_output_tokens: int = 2048,
    ) -> Generation[Document]:
        self.access.check(self.vendor, paid=self.vendor != "ollama")
        if (
            not system.strip()
            or not prompt.strip()
            or len(prompt) > 128_000
            or not 1 <= max_output_tokens <= 16_384
        ):
            raise ValueError("Invalid prompt or output-token limit")
        url, headers, payload = self._payload(system, prompt, output.model_json_schema(), max_output_tokens)

        async def submit() -> dict:
            response = await request(self.client, "POST", url, headers=headers, data=payload, write=True)
            try:
                raw, tokens_in, tokens_out = self._extract(json_object(response))
                document = output.model_validate_json(raw)
            except (ValidationError, IndexError, KeyError, TypeError):
                raise InvalidResponse("Language provider returned an invalid structured document") from None
            return {
                "document": document.model_dump(mode="json"),
                "input_tokens": tokens_in,
                "output_tokens": tokens_out,
            }

        result = await self.journal.execute(key, {"url": url, "payload": payload}, submit)
        return Generation(
            output.model_validate(result["document"]),
            result["input_tokens"],
            result["output_tokens"],
        )
