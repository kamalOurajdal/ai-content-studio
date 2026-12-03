"""Initialize local secrets once without printing them."""

from pathlib import Path
import os
import secrets

root = Path(__file__).resolve().parents[1]
try:
    fd = os.open(root / ".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    pass
else:
    template = (root / ".env.example").read_text()
    for key in [
        "STUDIO_TOKEN",
        "STUDIO_SIGNING_KEY",
        "POSTGRES_PASSWORD",
        "N8N_ENCRYPTION_KEY",
        "STUDIO_OBJECT_SECRET",
    ]:
        template = template.replace(key + "=\n", key + "=" + secrets.token_hex(32) + "\n")
    with os.fdopen(fd, "w") as f:
        f.write(template)
