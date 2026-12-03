# Implementation plan

Start with one production unit: a channel submits an idea, a durable workflow produces a revision, and an operator reviews the rendered MP4. The API and workers share typed Python domain models. PostgreSQL records ownership, lifecycle, revision snapshots, scheduling and audit events. Media stays outside the database. The worker passes revision IDs between Temporal activities.

1. Bootstrap schema, authenticated API, typed content contracts, offline providers and local runner. Test transactions and recovery.
2. Produce original motion graphics, measured narration, captions, render manifest, technical QC, and a reproducible sample. Test a real encode.
3. Add isolated credential-gated HTTP adapters with recorded contract fixtures, then budget protection before any production activation.
4. Review exact revisions, change storyboards, regenerate scenes and enforce publication gates.
5. Discover topics from configured authoritative feeds, preserve source links and expose editorial limits.
6. Schedule independently per destination, process development publications and surface uncertain external outcomes.
7. Connect the Angular dashboard to the API, including review, costs and provider availability.
8. Persist authorized analytics observations and compare sufficiently populated cohorts.
9. Exercise failure paths, deployment and worker recovery. Keep remaining production acceptance gates in PROGRESS.md.

## Runtime boundaries

The dashboard and n8n are API clients. The API commits new revisions before a dispatcher starts Temporal with a stable workflow ID. Each completed production stage checkpoints artifacts or database state. Revision changes initiate a fresh execution and fence stale writers. Scenes share content-addressed narration across revisions. The local single-worker runner exercises the same activities with SQLite and a private media directory. Published destinations have independent job rows.

## Trust boundaries

Workspace and role derive from operator credentials. Media URLs are short-lived and bound to project revision and artifact. Only predefined output names and structured composition data reach renderer processes. Source feeds and provider hosts are operator-defined. Review remains mandatory for every development export. No vendor secret enters prompts, webhook payloads, browser responses or generated workflows.
