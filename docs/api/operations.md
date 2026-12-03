# Studio API

The versioned base path is `/api/v1`. Open `/docs` on the running service for the request schemas and interactive examples. API clients authenticate with `Authorization: Bearer <operator token>`. `GET /healthz` and `GET /readyz` are public. Readiness checks database schema access and signing configuration.

## Submit a manual idea

```bash
set -a
source .env
set +a
curl --fail-with-body http://127.0.0.1:8000/api/v1/projects \
  -H "Authorization: Bearer $STUDIO_TOKEN" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: first-lunar-film' \
  -d '{"idea":"Why does the Moon show Earth the same face?","channel_id":"observatory","content_type":"educational","profile":"balanced","duration_seconds":75,"budget_usd":1}'
```

A successful submission returns HTTP 202, a project ID and revision. Reuse the same key and payload after a network interruption. Changing the payload under the same key returns 409. Read `GET /projects/{id}` for scenes, research, events, expiring artifact links and quality measurements. `GET /projects/{id}/events?after=0` streams SSE with event IDs. List endpoints accept bounded limit and offset.

| Operation | Endpoint | Accepted input |
| --- | --- | --- |
| Revise narration or storyboard | PATCH /projects/{id}/script or /storyboard | Current version and complete ordered scenes |
| Regenerate one scene | POST /projects/{id}/scenes/{scene}/regenerate | Current version |
| Approve, reject, cancel or retry | POST /projects/{id}/{action} | Current version, optional reason |
| Schedule development delivery | POST /projects/{id}/schedule | Current version, destination and ISO 8601 time with UTC offset |
| Run discovery | POST /trends/discover | Authenticated editor |
| Inspect workspace spending | GET /budget or /usage | Authenticated viewer |
| Inspect platform observations | GET /analytics | Authenticated viewer |

An administrator approves an exact passing revision. A stale revision returns 409. Revisions retain independent source files and checkpoints. The browser interprets the calendar's local input in the browser timezone, and the API stores the corresponding UTC instant. Channel automation uses the channel's IANA timezone. API subroutes in the table are relative to the versioned base.

## Factual evidence

A factual idea outside the offline evidence pack pauses with a diagnostic. Submit `PUT /projects/{id}/research` for a failed, cancelled or rejected revision with `version` and `claims`. Each claim has a `statement` and at least two `sources`. Each source includes `url`, `excerpt`, and optional ISO `published` date. The worker accepts distinct approved primary publishers, fetches bounded HTTPS HTML and verifies each passage against the source text. Inspect the resulting claim-to-source mappings before approval. An editor judges whether the retrieved passages support the statement. The offline script uses those claims directly, so a short evidence pack can require a storyboard edit to reach the requested duration.

## Identity and access

The initial operator token belongs to the seeded Studio workspace. Configure additional operators with server-only `STUDIO_OPERATORS`, a JSON array of records with `sha256` (SHA-256 of a strong token), `workspace_id`, `name` and `role`. The recognized roles are viewer, editor and admin. Provision the target workspace and channels before assigning another workspace. Tokens can be rotated in the environment. The UI keeps the current token in session storage until sign-out. Asset links grant temporary read access until expiry.
