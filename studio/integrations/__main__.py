"""Operator CLI. Run with --help for the credential-gated account and delivery commands."""

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

import httpx
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from studio.db import engine
from studio.service import Problem

from .buffer import Binding, BufferAdapter
from .delivery import ReleaseMetadata, bind, deliver, delivery_settings, reconcile
from .journal import OperationJournal
from .transport import Access, ProviderError, RateLimited


def arguments():
    parser = argparse.ArgumentParser(prog="python -m studio.integrations")
    parser.add_argument("--workspace", default="studio")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "organizations",
        help="List organizations authorized by the current Buffer credential",
    )
    channels = commands.add_parser("channels", help="List authorized remote channels")
    channels.add_argument("organization")
    configure = commands.add_parser("bind", help="Bind a local channel to an authorized owner account")
    configure.add_argument("channel_id")
    configure.add_argument("service", choices=["youtube", "tiktok", "instagram", "facebook"])
    configure.add_argument("organization")
    configure.add_argument("remote_channel")
    configure.add_argument("--enable-publishing", action="store_true")
    post = commands.add_parser("publish", help="Stage an approved revision and schedule one real Buffer post")
    post.add_argument("project")
    post.add_argument("version", type=int)
    post.add_argument("platform", choices=["youtube", "tiktok", "instagram", "facebook"])
    post.add_argument("--at", type=datetime.fromisoformat, required=True)
    post.add_argument("--metadata", type=Path, required=True, help="UTF-8 JSON release metadata")
    post.add_argument(
        "--confirm-publication",
        action="store_true",
        required=True,
        help="Authorize staging the approved MP4 at the public media origin and scheduling delivery",
    )
    rec = commands.add_parser("reconcile", help="Refresh one live post by its local publication ID")
    rec.add_argument("publication")
    rec.add_argument(
        "--remote-id",
        help="Recover an uncertain submission by matching its source, text, time and account",
    )
    rec.add_argument("--metrics", action="store_true")
    return parser.parse_args()


async def run(args):
    access = Access.from_env()
    hosts = frozenset({delivery_settings()[2]}) if args.command == "publish" else frozenset()
    async with httpx.AsyncClient(trust_env=False) as http:
        adapter = BufferAdapter(http, OperationJournal(engine()), access, hosts)
        if args.command == "organizations":
            return await adapter.organizations()
        if args.command == "channels":
            return await adapter.channels(args.organization)
        if args.command == "bind":
            binding = Binding(
                service=args.service,
                organization=args.organization,
                channel=args.remote_channel,
                auto_publish=args.enable_publishing,
            )
            await bind(adapter, args.workspace, args.channel_id, binding)
            return {
                "channel": args.channel_id,
                "service": args.service,
                "enabled": binding.auto_publish,
            }
        if args.command == "publish":
            result = await deliver(
                adapter,
                args.workspace,
                args.project,
                args.version,
                args.platform,
                args.at,
                ReleaseMetadata.model_validate_json(args.metadata.read_bytes()),
            )
        else:
            result = await reconcile(
                adapter,
                args.workspace,
                args.publication,
                remote_id=args.remote_id,
                metrics=args.metrics,
            )
        return {
            "id": result["id"],
            "provider_id": result["external_id"],
            "platform": result["platform"],
            "status": result["status"],
        }


def main():
    args = arguments()
    try:
        print(json.dumps(asyncio.run(run(args)), indent=2))
    except RateLimited as exc:
        print(
            f"Rate limited. Retry after {exc.retry_after_seconds or 'the provider reset'} seconds.",
            file=sys.stderr,
        )
        return 1
    except (ValidationError, IntegrityError):
        print("Release metadata or channel binding failed validation.", file=sys.stderr)
        return 1
    except (ProviderError, Problem, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
