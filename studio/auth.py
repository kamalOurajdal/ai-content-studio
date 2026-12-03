"""Server-side operator credentials, scoped to workspaces and roles."""

import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from .config import settings
from .service import Problem


@dataclass(frozen=True)
class Actor:
    workspace_id: str
    role: str
    name: str


bearer = HTTPBearer(auto_error=False)


def actor(auth: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if not auth:
        raise Problem(401, "Supply an operator bearer token")
    supplied = hashlib.sha256(auth.credentials.encode()).hexdigest()
    token = settings().token
    if len(token) >= 32 and hmac.compare_digest(supplied, hashlib.sha256(token.encode()).hexdigest()):
        return Actor("studio", "admin", "operator")
    for entry in json.loads(os.getenv("STUDIO_OPERATORS", "[]")):
        if hmac.compare_digest(supplied, entry["sha256"]) and entry["role"] in {"viewer", "editor", "admin"}:
            return Actor(entry["workspace_id"], entry["role"], entry["name"])
    raise Problem(401, "Invalid operator credential")


def editor(a: Actor = Depends(actor)):
    if a.role not in {"editor", "admin"}:
        raise Problem(403, "Editor role required")
    return a


def admin(a: Actor = Depends(actor)):
    if a.role != "admin":
        raise Problem(403, "Administrator role required")
    return a
