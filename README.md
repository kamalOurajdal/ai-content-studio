# AI Content Automation Studio

Produce, review and schedule short vertical films from a local workspace. The included lunar rotation film runs for **71.3 seconds** and uses original Remotion motion graphics, synthetic narration, aligned captions and an FFmpeg audio mix.

[Play the sample MP4](examples/lunar-rotation/final.mp4) · [Quality measurements](examples/lunar-rotation/quality.json) · [Implementation status](PROGRESS.md)

## Run on Linux

Install Python 3.12 with venv, Node 24 LTS, npm, GNU Make, FFmpeg, FFprobe, the Flite shared library, DejaVu fonts and Chrome or Chromium. On Debian-family Linux the media packages are available as `ffmpeg libflite1 fonts-dejavu-core`. Set `CHROME_BIN` to the installed browser executable for Remotion. The packaged Docker image includes Chromium. First setup needs access to PyPI and the npm registry.

```bash
make setup
export CHROME_BIN=/usr/bin/google-chrome
make dev
```

Open **http://127.0.0.1:8000** and enter the generated `STUDIO_TOKEN` from the private `.env` file. The local launcher starts both the API and a worker. Set `STUDIO_PORT` to choose a different port. Interactive API documentation is at `/docs`. A new workspace starts with the Observatory channel and an empty project library.

In **Content Studio**, select **Use lunar example**, then **Create project**. The project page displays stage updates and the final preview. Review the script, quality report and exact revision before approval. The calendar and dashboard scheduling controls create development simulations. Real account binding and release require the separate operator commands in the provider guide.

```bash
make demo                    # reproduce the sample into examples/lunar-rotation
make test                    # includes shipped movie and provider contract checks
RUN_MEDIA_TESTS=1 make test   # create a fresh vertical MP4 through the API and approve it
make lint
make contracts               # regenerate Angular API model types
```

To run with no browser dependency, set `VIDEO_RENDERER=ffmpeg` in `.env`. This selects a second animated atlas composition. The FFmpeg pipeline also produces the preview, thumbnail, SRT, VTT, word timings, manifest and QC report. Offline fiction uses a deterministic writing fixture. The supplied factual example includes primary evidence from NASA and ESA. Additional factual subjects can use the evidence intake API and an explicitly configured language provider.

## Services

| Component | Responsibility |
| --- | --- |
| Angular dashboard | Idea submission, live project inspection, reviews, schedules, channel creation, costs and account information |
| FastAPI and SQLAlchemy | Authentication, workspace authorization, transactions, versioned REST and SSE |
| Temporal and Python workers | Durable production, checkpoints, retry policy and independent rendering capacity |
| Remotion and FFmpeg | Scene composition, animation, captions, narration mixing, encoding and quality control |
| n8n | Scheduled triggers, authenticated intake, Telegram, reports and notifications |
| SQLite or PostgreSQL | Development state or multi-worker transactions and durable ledgers |
| Local disk or S3-compatible storage | Private artifacts, checksums and temporary preview access |

## Operator guides

- [Architecture and implementation plan](docs/architecture/implementation.md)
- [Architecture decisions](docs/adr/0001-production-boundaries.md)
- [API operations and evidence intake](docs/api/operations.md)
- [Provider contracts, eligibility, account connection and live release](docs/providers/verification.md)
- [Configuration, Docker, n8n, Telegram, backups and recovery](docs/deployment/operations.md)
- [Verification evidence and remaining work](PROGRESS.md)
