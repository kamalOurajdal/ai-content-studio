# Repository conventions

Use Python 3.12 and Node 24 LTS. Run commands at the repository root. Keep locks synchronized with the Python requirements and each Node package manifest. Start by reading README.md, PROGRESS.md and the ADRs.

- Keep REST, n8n, Telegram and CLI entry points thin. Share transactional operations in studio/service.py. Scope every authenticated read and write to the token's workspace.
- Temporal owns distributed production. Activities receive IDs, reload revision state and checkpoint completed work. New activity ordering requires workflow compatibility planning. Use the local runner for development.
- Preserve revision-specific approvals. Editing a scene or changing its seed creates a new revision. Fence stale executions and verify media checksums before real delivery.
- Before submitting a paid job, reserve a reviewed ceiling and persist an immutable operation intent. Record external IDs immediately. Ambiguous writes require reconciliation. Keep simulations distinguishable from published posts.
- Keep all account keys and encryption material outside source control. Use a local ignored .env or a deployment secret store. Use argument arrays for subprocesses. Render validated scene data using reviewed templates.
- Make schema changes through new Alembic revisions. Preserve the frozen initial schema. Regenerate dashboard types with make contracts after touching request/response contracts.
- Use deterministic fixtures and mocked HTTP for routine tests. Never authorize spending, benchmark runs or public posts from CI. Test renderer changes with an actual movie, FFprobe and a visual frame check.
- Run make lint and make test. Set RUN_MEDIA_TESTS=1 for a fresh encode. Use a dedicated test server for Temporal crash recovery. Update PROGRESS.md with executed checks and outstanding acceptance gates.
