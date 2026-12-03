# Provider and publishing verification

Contract review date **2026-12-03**. The integration tests use HTTP fixtures and temporary databases. Live generation, distribution-bucket access, paid account limits, channel eligibility and successful publication still require verification with the owner's account. An English-language audience in the United States can be selected independently of the operator's residence in Morocco.

## Generation contracts

| Route | Supported operation | Authentication, limits and commercial considerations |
| --- | --- | --- |
| OpenAI | Structured Responses API scripts, portrait GPT Image output | Server bearer key. Choose an available model with schema support. Input and output have separate token rates and account limits apply to requests and tokens. Morocco is listed. Review the agreement covering the account and input rights. [Responses](https://developers.openai.com/api/reference/resources/responses/methods/create) · [Images](https://developers.openai.com/api/reference/resources/images/methods/generate) · [Prices](https://developers.openai.com/api/docs/pricing) · [Limits](https://developers.openai.com/api/docs/guides/rate-limits) · [Countries](https://help.openai.com/en/articles/7947663-chatgpt-and-openai-api-supported-countries-and-territories) · [Terms](https://openai.com/policies/services-agreement/) |
| Google Gemini | Structured generateContent scripts, 9:16 generated images, reference-image editing | Server API key. Choose a supported text or image model. Project, tier, model and token limits apply. The free and paid tiers have different data terms. Morocco is listed. The Gemini API documentation marks Imagen as retired. [Structured generation](https://ai.google.dev/api/generate-content) · [Images](https://ai.google.dev/gemini-api/docs/image-generation) · [Imagen migration](https://ai.google.dev/gemini-api/docs/imagen) · [Prices](https://ai.google.dev/gemini-api/docs/pricing) · [Limits](https://ai.google.dev/gemini-api/docs/rate-limits) · [Regions](https://ai.google.dev/gemini-api/docs/available-regions) · [Terms](https://ai.google.dev/gemini-api/terms) |
| Anthropic Claude | Messages API scripts using output_config.format JSON Schema | Server API key and version header. Choose a model with structured output. Throughput and input/output rates depend on model and tier. Morocco is listed. [Messages](https://platform.claude.com/docs/en/api/messages/create) · [Prices](https://platform.claude.com/docs/en/about-claude/pricing) · [Limits](https://platform.claude.com/docs/en/api/rate-limits) · [Regions](https://www.anthropic.com/legal/supported-regions) · [Terms](https://www.anthropic.com/legal/commercial-terms) |
| Ollama | Local chat using the requested JSON schema | Inference targets loopback. Select an installed local model with suitable redistribution and commercial terms. Disable cloud features in the Ollama server for local-only operation. CPU/GPU resources determine throughput. [API](https://docs.ollama.com/api/chat) · [Server configuration](https://docs.ollama.com/faq) |
| ElevenLabs | Voice-ID narration, model, speed, stability, pronunciation dictionaries, aligned word timings | Server xi-api-key. Supply a voice authorized for the channel. The adapter maps original character times to words, requires matching script text, and persists an audio object reference. Price depends on model and plan. Starter, for example, lists 3 concurrent Multilingual v2 calls. Commercial use requires appropriate rights and eligible output generated under a paid plan. Beta and free-plan licenses have restrictions. [Timing API](https://elevenlabs.io/docs/api-reference/text-to-speech/convert-with-timestamps) · [Plans](https://elevenlabs.io/pricing/api) · [Concurrency](https://elevenlabs.io/docs/models) · [Commercial terms](https://elevenlabs.io/docs/help-center/legal/can-i-publish-the-content-i-generate-on-the-platform) |

### fal image and motion routes

| Registry key | Supported portrait scene inputs | Official schema |
| --- | --- | --- |
| flux | One image, seed control | [FLUX schnell](https://fal.ai/models/fal-ai/flux/schnell/api) |
| veo | 4, 6 or 8 seconds, 720p, optional native audio and seed | [Veo 3.1 Fast](https://fal.ai/models/fal-ai/veo3.1/fast/api) |
| seedance | 2–12 seconds, 720p, optional seed | [Seedance 1.0 Pro](https://fal.ai/models/fal-ai/bytedance/seedance/v1/pro/text-to-video/api) |
| wan | 2–10 seconds, 16 fps generation, 720p, optional seed | [Wan 2.2 A14B](https://fal.ai/models/fal-ai/wan/v2.2-a14b/text-to-video/api) |
| kling | Licensed first frame, optional matching end frame, 5 or 10 seconds. Prepare the image in the intended aspect ratio | [Kling 2.5 Turbo Pro](https://fal.ai/models/fal-ai/kling-video/v2.5-turbo/pro/image-to-video/api) |

Each route submits once to the queue with a server key, persists the request ID, and supports polling, result retrieval and best-effort cancellation. The fixed queue host and documented owner/application path prevent a returned URL from redirecting the credential. Input asset hosts are allowlisted. Prices use the endpoint's billing unit, e.g. FLUX schnell lists USD 0.003 per megapixel at review. Check the selected model, account rate, audio/resolution multipliers, concurrency allowance and commercial terms before reserving funds. fal credentials and approved subscription geography have not been verified here. [Queue contract](https://fal.ai/docs/documentation/model-apis/inference/queue) · [Unit pricing API](https://fal.ai/docs/documentation/model-apis/pricing) · [Public prices](https://fal.ai/pricing) · [Terms](https://fal.ai/terms)

## Running a real script activity

The local worker uses the mock editorial provider by default. To use a configured script route, supply these variables **only on the intended script worker**.

| Setting | Value |
| --- | --- |
| STUDIO_SCRIPT_PROVIDER | openai, gemini, anthropic or ollama |
| STUDIO_LIVE_ADAPTERS | Comma-separated server-side allowlist including the exact provider |
| STUDIO_ALLOW_PAID | 1 enables paid calls, defaults off |
| STUDIO_SCRIPT_MODEL | Authorized model ID from the account, compatible with the output schema |
| STUDIO_SCRIPT_CONTEXT_TOKENS | The model's effective maximum input token count. This is the conservative reservation ceiling |
| STUDIO_SCRIPT_OUTPUT_TOKENS | Generation ceiling, default 2048 |
| STUDIO_SCRIPT_INPUT_USD_MTOK, STUDIO_SCRIPT_OUTPUT_USD_MTOK | Current account's applicable standard USD rates per million tokens at the configured context length. Use applicable billing tier and terms. Cloud routes require positive values |
| OPENAI_API_KEY, GEMINI_API_KEY, ANTHROPIC_API_KEY | The single credential for the chosen remote route |

The worker reserves its maximum charge against the revision and workspace ledgers before requesting a script. On success it records usage, model, rate snapshot, prompt digest and scene source IDs. Replays reuse the persisted result. A provider timeout leaves the reservation outstanding until the account's record can be reconciled. Missing token usage or a measured cost exceeding the operator's price ceiling sends the run for investigation. No automatic model substitution occurs.

Fal, premium voice and external image adapters are available as worker-facing Python interfaces. Pass an HTTP client, OperationJournal, Access policy and a stable operation key. A successful binary generation calls the supplied store function and persists its key. Production sequence wiring and end-to-end validation for these media routes are pending. Paid benchmarks need a separately authorized budget.

## Connecting an authorized social account

The operator CLI runs on the trusted server, using its database connection. First connect the intended profiles through the account owner's Buffer settings, obtain the owner's personal API key and inject it as BUFFER_API_KEY. Include buffer in STUDIO_LIVE_ADAPTERS. Apply all database migrations. The CLI acts with the server operator's privileges.

```bash
python -m studio.integrations organizations
python -m studio.integrations channels ORGANIZATION_ID
python -m studio.integrations bind observatory instagram ORGANIZATION_ID REMOTE_CHANNEL_ID --enable-publishing
```

Binding verifies that the organization returned the specified channel and platform. Omit the enable flag to create or update a disabled binding. Live delivery requires the per-account opt-in and STUDIO_ALLOW_PUBLISH=1. The dashboard's scheduling path remains a local simulation. Multi-user OAuth account enrollment is pending. Buffer documents authorization-code PKCE for that use case. Personal keys can have access to multiple organizations. [Authentication and scope](https://developers.buffer.com/guides/authentication.md) · [Channels](https://developers.buffer.com/examples/get-channels.md)

Configure STUDIO_DELIVERY_BUCKET as a dedicated publicly readable distribution bucket, separate from the private production bucket. Point STUDIO_DELIVERY_ORIGIN at its stable HTTPS media origin. The same server-side AWS/S3 endpoint settings and credentials must permit access. The CLI verifies the approved MP4's recorded SHA-256 and size while reading it, then uploads it under approved/{sha256}.mp4. Keep the object accessible until Buffer finishes fetching it for delivery. Approval preview URLs expire and serve a different purpose. [Buffer media hosting](https://developers.buffer.com/guides/hosting-media.md)

Write the platform caption and any required audience settings to a local JSON file. This example configures a YouTube Short.

```json
{"caption":"An animated explanation of our Moon's familiar face.","youtube_title":"Why the Moon shows one face","youtube_category":"28","made_for_kids":false,"youtube_privacy":"private"}
```

Use the project ID, current approved version and an explicit future time with UTC offset. The publish command releases that exact MP4 to the public media bucket even if the social post has private visibility. The output includes a local publication ID for reconciliation.

```bash
python -m studio.integrations publish PROJECT_ID 1 youtube --at 2027-02-01T18:30:00-05:00 --metadata release.json --confirm-publication
python -m studio.integrations reconcile PUBLICATION_ID
python -m studio.integrations reconcile PUBLICATION_ID --metrics
```

The adapter checks the authorized destination before requesting creation. An accepted Buffer ID records the remote post and its current state. A later status read establishes delivery. Analytics snapshots use Buffer's observation timestamp and preserve metric units. Account-level rate limits cover 15-minute, daily and monthly windows. For example, the free personal key allowance at review is 150 requests per 15 minutes and 600 per day, subject to an additional monthly limit. The CLI surfaces Retry-After. Metrics require suitable access available with a personal key and may be absent. [Scheduling](https://developers.buffer.com/guides/posts-and-scheduling.md) · [Limits](https://developers.buffer.com/guides/api-limits.md) · [Plans](https://buffer.com/pricing) · [Metrics](https://developers.buffer.com/guides/post-metrics.md)

### Platform review

| Destination | Current delivery decision |
| --- | --- |
| Instagram | An eligible account can schedule a Reel with the AI disclosure set. Confirm the account supports automatic posting. Personal profiles may need notification publishing. Direct Meta publishing targets professional accounts. [Buffer Reel metadata](https://developers.buffer.com/types/InstagramPostMetadataInput.md) · [Meta publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing/) |
| YouTube | The operator supplies title, category, privacy and made-for-kids selection. The adapter sets short type and synthetic disclosure. The separate direct upload API requires authorized OAuth and may restrict unaudited projects to private uploads. Current documentation specifies a dedicated upload quota. [Buffer YouTube metadata](https://developers.buffer.com/types/YoutubePostMetadataInput.md) · [YouTube upload](https://developers.google.com/youtube/v3/docs/videos/insert) |
| TikTok | Manual review. Direct Post requires creator controls and consent, and the direct API guidelines explicitly rule out private team-only uploader utilities. The Buffer metadata schema does not expose all of the creator choices required for this flow. [TikTok guidelines](https://developers.tiktok.com/docs/en/content-sharing-guidelines) · [Direct Post](https://developers.tiktok.com/doc/content-posting-api-get-started/) · [Buffer TikTok metadata](https://developers.buffer.com/types/TikTokPostMetadataInput.md) |
| Facebook | This pipeline generates synthetic media. The reviewed Buffer Facebook metadata schema provides Reel type and omits the native synthetic disclosure option, so live submission requests require manual handling. Direct Facebook Reels uses Page authorization, an upload session and a rolling 24-hour publication cap. [Buffer Facebook metadata](https://developers.buffer.com/types/FacebookPostMetadataInput.md) · [Meta Reels API](https://developers.facebook.com/docs/video-api/guides/reels-publishing/) |

The US audience setting carries no assumptions about a Moroccan account's monetization, payment method, account type or app-review eligibility. Verify these in the actual platform and provider accounts before live use.

### Interrupted submissions

A database transaction records each immutable operation intent before the network call. Repeating the same key with changed input fails. A receipt lets another worker reuse an accepted result. An interruption between remote acceptance and receipt persistence leaves the operation uncertain and blocks further submissions. For a Buffer post, find the original entry in the authorized Buffer account and run the command below. The service matches organization binding, channel, caption, scheduled time and approved media URL before linking a previously unknown remote ID. Buffer may transcode a source URL. A mismatch leaves the job unresolved for operator review.

```bash
python -m studio.integrations reconcile PUBLICATION_ID --remote-id BUFFER_POST_ID
```

Retain media, receipts and unresolved operations during backup and restore. Restoring an older database snapshot requires reconciling later real submissions with the provider before restarting paid or publishing workers.

## Discovery eligibility

Google Trends offers a restricted alpha application. YouTube documents a mostPopular chart and region filter. Reddit commercial data use requires compliance with its developer and access policies. Use owner-authorized sources and preserve source dates and attribution. No paid trend-data subscription or app review has been verified in this environment. [Google Trends API](https://developers.google.com/search/apis/trends) · [YouTube chart API](https://developers.google.com/youtube/v3/docs/videos/list) · [Reddit access](https://support.reddithelp.com/hc/en-us/articles/14945211791892-Developer-Platform-Accessing-Reddit-Data)

## Research and semantic discovery

The local evidence pack and operator-provided primary sources work independently of a search subscription. To enable automated factual research for other subjects, configure `STUDIO_RESEARCH_PROVIDER=brave`, allow `brave,ollama` in `STUDIO_LIVE_ADAPTERS`, enable paid access and supply `BRAVE_SEARCH_API_KEY`, the verified per-query ceiling `STUDIO_SEARCH_USD_PER_QUERY` and an installed `STUDIO_RESEARCH_OLLAMA_MODEL`. Search selects candidate URLs. The worker then fetches bounded HTML on approved publisher domains. The local model proposes claims with source passages. The validator checks that every cited URL was retrieved and that verbatim passages occur at two independent publishers. Missing corroboration stops production for evidence review. The retrieved text is treated as data and cannot invoke tools. Search charges remain reserved until their invoice is reconciled. [Brave Search API](https://api-dashboard.search.brave.com/documentation/services/web-search) · [Brave plans](https://brave.com/search/api/) · [Ollama structured output](https://docs.ollama.com/capabilities/structured-outputs)

For semantic topic deduplication, set `STUDIO_EMBED_MODEL` to a licensed local Ollama embedding model. Vectors are compared within one workspace and model version. A compact synonym/term-overlap filter works on hosts without model weights. PostgreSQL stores vectors as JSON for the initial single-operator scale. Migrate to a pgvector index before growing to large topic archives. [Ollama embeddings API](https://docs.ollama.com/api/embed)
