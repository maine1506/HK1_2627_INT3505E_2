"""Tạo mật khẩu local và token renderer; không in secrets và không ghi đè file cũ."""
import secrets
from pathlib import Path

destination = Path(__file__).parent / ".env"
if destination.exists():
    print(".env already exists; unchanged.")
else:
    destination.write_text(
        f"GRAFANA_ADMIN_PASSWORD={secrets.token_hex(24)}\nRENDERER_TOKEN={secrets.token_hex(32)}\n",
        encoding="utf-8",
    )
    print("Created local .env (ignored by Git). Grafana has anonymous Viewer access on localhost.")
