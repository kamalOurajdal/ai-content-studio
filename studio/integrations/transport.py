"""Provider errors contain neither credentials nor response bodies."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx


class ProviderError(RuntimeError):
    pass


class ProviderDisabled(ProviderError):
    pass


class Rejected(ProviderError):
    """The provider definitively declined the operation."""


class RateLimited(Rejected):
    def __init__(self, seconds: int | None):
        super().__init__("Provider rate limit reached")
        self.retry_after_seconds = seconds


class OutcomeUnknown(ProviderError):
    """Reconcile against the provider before any further submission."""


class ReadUnavailable(ProviderError):
    """A repeatable read failed temporarily."""


class InvalidResponse(ProviderError):
    pass


@dataclass(frozen=True)
class Access:
    enabled: frozenset[str] = frozenset()
    paid: bool = False
    publishing: bool = False

    @classmethod
    def from_env(cls) -> "Access":
        enabled = frozenset(x.strip() for x in os.getenv("STUDIO_LIVE_ADAPTERS", "").split(",") if x.strip())
        return cls(
            enabled,
            os.getenv("STUDIO_ALLOW_PAID") == "1",
            os.getenv("STUDIO_ALLOW_PUBLISH") == "1",
        )

    def check(self, provider: str, *, paid: bool = False, publish: bool = False) -> None:
        if provider not in self.enabled or (paid and not self.paid) or (publish and not self.publishing):
            raise ProviderDisabled(f"{provider} is disabled for this operation")


def api_key(variable: str, secrets: Mapping[str, str] | None) -> str:
    value = (os.environ if secrets is None else secrets).get(variable, "").strip()
    if not value:
        raise ProviderDisabled(f"Missing server credential {variable}")
    return value


async def request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    data: dict | None = None,
    write: bool = False,
) -> httpx.Response:
    try:
        response = await client.request(
            method, url, json=data, headers=headers, timeout=90, follow_redirects=False
        )
    except httpx.TransportError:
        if write:
            raise OutcomeUnknown("Transport interrupted during submission") from None
        raise ReadUnavailable("Provider unavailable for status check") from None
    if response.status_code == 429:
        retry = response.headers.get("Retry-After", "")
        raise RateLimited(int(retry) if retry.isdecimal() and len(retry) < 10 else None)
    if response.status_code >= 500 or response.status_code in (408, 409):
        if write:
            raise OutcomeUnknown(f"Provider returned HTTP {response.status_code} during submission")
        raise ReadUnavailable(f"Provider read returned HTTP {response.status_code}")
    if not response.is_success:
        raise Rejected(f"Provider declined operation with HTTP {response.status_code}")
    return response


def json_object(response: httpx.Response) -> dict[str, Any]:
    try:
        value = response.json()
    except ValueError:
        raise InvalidResponse("Provider returned invalid JSON") from None
    if not isinstance(value, dict):
        raise InvalidResponse("Provider returned an unexpected JSON type")
    return value
