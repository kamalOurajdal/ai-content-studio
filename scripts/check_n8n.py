"""Roundtrip import uncredentialed workflows into a disposable n8n/PostgreSQL instance."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time


def main():
    root = Path(__file__).resolve().parents[1]
    binary = os.environ.get("N8N_BINARY", "n8n")
    with tempfile.TemporaryDirectory(prefix="n8n-studio-") as scratch:
        password = secrets.token_hex(32)
        env = {
            **os.environ,
            "POSTGRES_PASSWORD": password,
            "DB_POSTGRESDB_PASSWORD": password,
            "DB_POSTGRESDB_USER": "postgres",
            "DB_TYPE": "postgresdb",
            "DB_POSTGRESDB_DATABASE": "postgres",
            "DB_POSTGRESDB_HOST": "127.0.0.1",
            "N8N_ENCRYPTION_KEY": secrets.token_hex(32),
            "N8N_DIAGNOSTICS_ENABLED": "false",
            "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
            "N8N_USER_FOLDER": scratch,
        }
        container = subprocess.check_output(
            [
                "docker",
                "run",
                "--pull=never",
                "--rm",
                "-d",
                "-p",
                "127.0.0.1::5432",
                "-e",
                "POSTGRES_PASSWORD",
                "postgres:16",
            ],
            env=env,
            text=True,
        ).strip()
        try:
            env["DB_POSTGRESDB_PORT"] = (
                subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True)
                .strip()
                .rsplit(":", 1)[1]
            )
            for _ in range(45):
                if (
                    subprocess.run(
                        ["docker", "exec", container, "pg_isready", "-h", "127.0.0.1"], capture_output=True
                    ).returncode
                    == 0
                ):
                    break
                time.sleep(0.5)
            subprocess.run(
                [binary, "import:workflow", "--separate", "--input=" + str(root / "workflows/n8n")],
                env=env,
                check=True,
                timeout=180,
            )
            dest = Path(scratch) / "export.json"
            subprocess.run(
                [binary, "export:workflow", "--all", "--output=" + str(dest)], env=env, check=True, timeout=90
            )
            actual = json.loads(dest.read_text())
            expected = [json.loads(f.read_text()) for f in (root / "workflows/n8n").glob("*.json")]
            assert {w["name"] for w in actual} == {w["name"] for w in expected}
            assert all(not w["active"] for w in actual)
            print(f"Verified {len(actual)} inactive n8n workflows by import and export.")
        finally:
            subprocess.run(["docker", "stop", container], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
