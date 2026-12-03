"""Authorized Buffer channels, exact-time scheduling, status, and optional metrics."""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Literal

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from .fal import hosted_asset
from .journal import OperationJournal
from .transport import (
    Access,
    InvalidResponse,
    OutcomeUnknown,
    Rejected,
    api_key,
    json_object,
    request,
)

GRAPHQL = "https://api.buffer.com"
CHANNELS = """query StudioChannels($org: OrganizationId!) {
  channels(input: {organizationId: $org}) {id name service}
}"""
POST = """query StudioPost($id: PostId!) {post(input: {id: $id}) {id channelId status externalLink text dueAt assets {source}}}"""
METRICS = """query StudioMetrics($id: PostId!) {
  post(input: {id: $id}) {id channelId metricsUpdatedAt metrics {type value unit}}
}"""
CREATE = """mutation StudioSchedule($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess {post {id channelId status externalLink text dueAt assets {source}}}
    ... on MutationError {message}
  }
}"""


class ManualReview(Rejected):
    pass


class Binding(BaseModel):
    """Server-owned channel settings after the owner selects a connected account."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    organization: str = Field(min_length=1)
    channel: str = Field(min_length=1)
    service: Literal["instagram", "facebook", "youtube", "tiktok"]
    auto_publish: bool = False


class Publication(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    caption: str = Field(min_length=1, max_length=5000)
    media_url: str
    publish_at: AwareDatetime
    ai_disclosure: bool
    requires_platform_review: bool = False
    youtube_title: str | None = Field(default=None, max_length=100)
    youtube_category: str | None = Field(default=None, pattern=r"^\d{1,3}$")
    made_for_kids: bool | None = None
    youtube_privacy: Literal["public", "unlisted", "private"] | None = None


class BufferAdapter:
    def __init__(
        self,
        client: httpx.AsyncClient,
        journal: OperationJournal,
        access: Access,
        media_hosts: frozenset[str],
        secrets: Mapping[str, str] | None = None,
    ):
        self.client, self.journal, self.access = client, journal, access
        self.media_hosts, self.secrets = media_hosts, secrets

    async def _query(self, query: str, variables: dict, *, write: bool = False) -> dict:
        self.access.check("buffer", publish=write)
        headers = {"Authorization": "Bearer " + api_key("BUFFER_API_KEY", self.secrets)}
        body = json_object(
            await request(
                self.client,
                "POST",
                GRAPHQL,
                headers=headers,
                data={"query": query, "variables": variables},
                write=write,
            )
        )
        if body.get("errors"):
            if write:
                raise OutcomeUnknown("Buffer reported a GraphQL error during creation")
            raise Rejected("Buffer denied query or the requested field is unavailable")
        if not isinstance(body.get("data"), dict):
            raise InvalidResponse("Missing Buffer response data")
        return body["data"]

    async def organizations(self) -> list[dict]:
        result = await self._query("query {account {organizations {id name}}}", {})
        return result["account"]["organizations"]

    async def channels(self, organization: str) -> list[dict]:
        result = await self._query(CHANNELS, {"org": organization})
        if not isinstance(result.get("channels"), list):
            raise InvalidResponse("Buffer channel list is unavailable")
        return result["channels"]

    async def post(self, binding: Binding, remote_id: str, *, metrics: bool = False) -> dict:
        result = (await self._query(METRICS if metrics else POST, {"id": remote_id})).get("post")
        if (
            not isinstance(result, dict)
            or result.get("channelId") != binding.channel
            or result.get("id") != remote_id
        ):
            raise Rejected("Remote post is unavailable for this channel")
        return result

    def payload(self, binding: Binding, draft: Publication) -> dict:
        self.access.check("buffer", publish=True)
        if not binding.auto_publish or draft.requires_platform_review:
            raise ManualReview("Channel or platform requires a manual publishing decision")
        if binding.service == "tiktok" or (binding.service == "facebook" and draft.ai_disclosure):
            raise ManualReview("Complete required creator controls or AI disclosure in the platform")
        media = hosted_asset(draft.media_url, self.media_hosts)
        if "?" in media:
            raise ValueError("Buffer delivery needs a stable public URL through publication")
        if binding.service == "youtube":
            if not (
                draft.youtube_title
                and draft.youtube_category
                and draft.youtube_privacy
                and draft.made_for_kids is not None
            ):
                raise ManualReview("YouTube requires title, category, privacy and audience decisions")
            metadata = {
                "title": draft.youtube_title,
                "categoryId": draft.youtube_category,
                "type": "short",
                "privacy": draft.youtube_privacy,
                "madeForKids": draft.made_for_kids,
                "isAiGenerated": draft.ai_disclosure,
            }
        elif binding.service == "instagram":
            metadata = {
                "type": "reel",
                "shouldShareToFeed": True,
                "isAiGenerated": draft.ai_disclosure,
            }
        else:
            metadata = {"type": "reel"}
        return {
            "channelId": binding.channel,
            "text": draft.caption,
            "schedulingType": "automatic",
            "mode": "customScheduled",
            "dueAt": draft.publish_at.astimezone(UTC).isoformat(),
            "metadata": {binding.service: metadata},
            "assets": [{"video": {"url": media}}],
        }

    async def schedule(self, key: str, binding: Binding, draft: Publication) -> dict:
        payload = self.payload(binding, draft)

        async def send() -> dict:
            if draft.publish_at <= datetime.now(UTC):
                raise Rejected("Publication time has elapsed")
            connected = await self.channels(binding.organization)
            if not any(
                c.get("id") == binding.channel and c.get("service") == binding.service for c in connected
            ):
                raise Rejected("Channel is unavailable in the authorized organization")
            result = (await self._query(CREATE, {"input": payload}, write=True)).get("createPost")
            if not isinstance(result, dict):
                raise InvalidResponse("Buffer create response missing")
            if result.get("__typename") == "PostActionSuccess":
                receipt = result.get("post", {})
                if receipt.get("id") and receipt.get("channelId") == binding.channel:
                    return receipt
                raise InvalidResponse("Missing Buffer post ID or channel mismatch")
            # Only a typed mutation error establishes a definitive rejection.
            if result.get("message"):
                raise Rejected("Buffer declined the post. Review channel permissions and post metadata.")
            raise OutcomeUnknown("Unknown Buffer create response")

        return await self.journal.execute(key, {"organization": binding.organization, "input": payload}, send)
