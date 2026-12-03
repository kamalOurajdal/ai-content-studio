# Deployment and operation

## Single host

Use the local Linux setup in the README for a credential-free installation. Run `make init` before Compose. This creates independent secrets in a mode-0600 .env file and preserves existing configuration. Then run `make compose`. The initializer migrates PostgreSQL and seeds the channel. The API, Temporal server, general workers and rendering worker run separately. Persistent named volumes hold PostgreSQL, working media and n8n state. Use `make logs` and `make down` for everyday operation.

The VPS overlay requires a DNS record and ports 80/443. Configure `STUDIO_DOMAIN` and run the following command on the authorized VPS. Caddy obtains a certificate and forwards HTTPS to the internal API. The overlay requires Compose 2.24.4 or newer for port-list reset. Set secrets and validate backup restoration before accepting live workloads. The self-hosted Temporal auto-setup image initializes databases for single-host operation. Deploy a managed Temporal namespace or follow a separately validated service upgrade procedure for high availability.

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.prod.yml up --build -d
docker compose up -d --scale render=2
```

Keep all workers for this deployment on the same media volume. S3 archives final artifacts and source clips. Cross-host workers currently require a shared POSIX working directory with advisory locking. Rendering capacity is one activity per render worker. `RENDER_CONCURRENCY` controls Chromium pages inside one render. General worker queues use `WORKER_CONCURRENCY`. The default deployment does not expose PostgreSQL or Temporal to the public network.

## Local object storage

For a local S3 endpoint, use `docker compose -f docker-compose.yml -f docker-compose.storage.yml up --build -d`. The overlay runs SeaweedFS with a persistent volume and a private bucket. New installations receive a separate `STUDIO_OBJECT_SECRET` through `make init`. For an existing .env, generate this key independently. Inside Compose the application writes to `http://objects:8333`; signed downloads point to the browser-reachable `S3_PUBLIC_ENDPOINT`. On a VPS, configure a TLS origin before enabling external previews. The compatible production alternative is a private S3 or Cloudflare R2 bucket with a restricted server credential. [SeaweedFS S3 quickstart](https://github.com/seaweedfs/seaweedfs#quick-start)

## Configuration

| Setting | Effect |
| --- | --- |
| STUDIO_DATA, DATABASE_URL | Private working directory and SQLAlchemy URL. Defaults to SQLite inside the working directory. |
| STUDIO_TOKEN, STUDIO_SIGNING_KEY, STUDIO_OPERATORS | Admin bearer secret, independent HMAC signing key, optional workspace-scoped role assignments |
| WORKFLOW_MODE, TEMPORAL_ADDRESS, TEMPORAL_NAMESPACE, WORKER_QUEUES | Local or Temporal coordinator, server, namespace, comma-separated queue roles |
| VIDEO_RENDERER, RENDER_HEIGHT, CHROME_BIN | Remotion or FFmpeg composition, final height, system Chromium executable |
| STORAGE_BUCKET, S3_ENDPOINT | Private S3/R2 bucket and optional endpoint. Use server-side AWS-compatible credentials or instance roles. |
| STUDIO_LIVE_ADAPTERS, STUDIO_ALLOW_PAID, STUDIO_ALLOW_PUBLISH | Independent adapter allowlist, spending and release switches. Disabled by default. |
| DAILY_LIMIT_USD, MONTHLY_LIMIT_USD, STUDIO_MAX_SCENE_USD, STUDIO_PAID_CONCURRENCY | Workspace UTC limits, paid scene ceiling, paid media slots |
| TREND_SOURCE, TREND_COUNTRY | fixture, nasa, or youtube. YouTube requires YOUTUBE_DATA_API_KEY and uses quota. |
| STUDIO_EMBED_MODEL | Optional installed local Ollama embedding model. The worker contacts loopback and compares normalized vectors stored with topics. |
| REQUESTS_PER_MINUTE | Per-client, per-process inbound limit. Configure a shared edge limit when scaling multiple API replicas. |
| OTEL_EXPORTER_OTLP_TRACES_ENDPOINT | Optional OTLP/HTTP trace endpoint. Install requirements-otel.lock before setting this. |
| TELEGRAM_USER_IDS, TELEGRAM_CHAT_ID, TELEGRAM_BOT_TOKEN | Authorized numeric users, private chat and bot credential |
| WHISPER_MODEL_DIR | Optional local Faster Whisper model for Telegram voice intake. Install faster-whisper in the worker/API environment and review the model license. |
| STUDIO_PUBLIC_ORIGIN | Optional HTTPS origin for expiring Telegram preview links |

Commercial vendor credentials, current pricing inputs and binding commands are documented separately. Initial generation and all tests use local assets. [Provider operations](../providers/verification.md)

### Paid motion and narration

Provision a spending ceiling per video and configure daily/monthly limits. For original fal scenes, enable `fal` in the adapter allowlist, set `STUDIO_ALLOW_PAID=1`, supply `FAL_KEY`, and choose `STUDIO_VISUAL_PROVIDER=veo|seedance|wan|flux`. Set `STUDIO_FAL_USD_PER_SCENE` to a verified ceiling for that exact model, `STUDIO_MAX_SCENE_USD`, `STUDIO_PROVIDER_MEDIA_HOSTS` to the verified delivery hostnames, and `STUDIO_FAL_LICENSE_NOTE` to the grant reviewed for your account. The planner reserves all scene quotes transactionally before queue submissions. Identical paid assets in the same project are reusable across revisions.

For licensed ElevenLabs narration, enable `elevenlabs`, provide `ELEVENLABS_API_KEY`, `STUDIO_VOICE_PROVIDER=elevenlabs`, `STUDIO_LICENSED_VOICE_ID`, `STUDIO_VOICE_MODEL` and the reviewed ceiling `STUDIO_VOICE_USD_PER_1K_CHARACTERS`. Flite is the default voice. Production derives subtitle times from provider alignment and measures the resulting audio.

Fal and voice charges remain reserved until their actual bill is available. Read `GET /usage` for cost IDs and record the corresponding verified charge with `PYTHONPATH=. .venv/bin/python scripts/reconcile_cost.py COST_ID USD INVOICE_REFERENCE`. Repeating a matching reconciliation is idempotent. Check uncertain generation requests in the vendor account before resolving their journals. Keep unconfirmed jobs from resubmitting.

Preview a comparison without spending with `PYTHONPATH=. .venv/bin/python scripts/benchmark.py`. Paid execution requires a unique run ID, explicit ceilings for every model, a total budget, the configured fal permission gates and `--authorize-paid`. Reuse the same run ID to resume. Review the generated clips and record quality with `--run RUN --grade MODEL=SCORE`. The report records elapsed time, quoted price, cost ledger ID and review score. The routing helper consumes measured quality and latency alongside the current quote.

## n8n and Telegram

Start `docker compose --profile automation up -d n8n` and open the editor at `http://127.0.0.1:5678`. Initialize owner access, then import the inactive JSON files from `workflows/n8n` using the editor or `docker compose exec n8n n8n import:workflow --separate --input=/imports`. Select credentials in the editor before activating a workflow. API URLs target the internal `api` service.

| Files | Credentials and input |
| --- | --- |
| daily-trends, scheduled-publishing, analytics, daily-budget, monthly-budget | Studio HTTP Header Auth with Authorization and an appropriate Bearer token. Budget reports are available in the execution output. |
| manual-idea, produce | Separate inbound Webhook Header Auth and outbound Studio HTTP Header Auth. POST a project body and a stable Idempotency-Key header. |
| telegram | BotFather token in the n8n Telegram credential on trigger and reply nodes. Configure the private chat and user allowlist in the API. Use a public HTTPS webhook URL secured by the Telegram trigger. |
| approval | Inbound header credential and admin Studio credential. Supply project_id, version, decision and optional reason. Limit this callback to trusted operators. |
| completed, failed | Admin Studio credential and server-side Telegram bot/chat configuration. The API deduplicates notifications and sends to the configured operator. |

The Telegram relay handles text and voice ideas, status queries and exact-revision approval callbacks. The dashboard supports scene edits and scheduling. Use only one active Telegram trigger per bot. Keep the n8n editor private and expose the required webhook routes through an authenticated TLS deployment. Scheduled publishing triggers operate in simulation. The Buffer operator CLI handles live delivery.

## Backup, retention and recovery

1. Quiesce generation, dispatch and publishing workers before taking a consistent backup. Record the UTC cutoff.
2. Back up the application database, both Temporal databases and every source/working media directory. For example, `docker compose exec -T db pg_dump -U studio -Fc studio > studio.dump`. Use the same command for the Temporal databases created by auto-setup. Store .env, n8n encryption material and the n8n volume in encrypted, access-controlled backup storage.
3. Restore to an empty isolated environment first. Create the destination database and run `docker compose exec -T db pg_restore -U studio --exit-on-error -d studio < studio.dump`. Restore the media prefix and compare recorded SHA-256 checksums. Restore both Temporal stores at a compatible server version.
4. Bring up the API with paid generation and live publishing disabled. Compare post IDs and ambiguous journal records with the authorized vendor accounts before resuming dispatch.
5. `make clean-cache` deletes rebuildable silent visual tracks after final artifact registration. Retain approved source media, manifests, paid receipts and publishing records until the owner's retention period expires. Apply separately reviewed bucket lifecycle rules to unreferenced backups and caches.

## Diagnosis

Read `GET /readyz`, the project history, QC JSON, the worker's structured logs and `GET /api/v1/metrics` with admin authorization. A missing or inaccessible source stops factual production. A duplicate idempotency key with a different payload returns 409. A revision conflict requires fetching the latest revision before acting. A failed technical check blocks approval. Edit the storyboard or regenerate an affected scene, then review the new version. An explicit retry resumes the last committed stage. Temporal restart acceptance uses an isolated namespace and terminates only the test worker process it created.

Check per-node CPU, available media volume space, worker queue subscriptions and the presence of Chromium, FFmpeg, FFprobe, DejaVu fonts and Flite when diagnosing a render failure. The shipped MP4 has a machine-readable quality report and a reproducible composition and narration track.
