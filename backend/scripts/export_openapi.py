"""Export the locked FastAPI OpenAPI specification to backend/openapi.json."""

import json
import os
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Use in-memory DB during static OpenAPI generation so no local file or external DB is touched.
os.environ["DATABASE_URL"] = ""
os.environ.setdefault("DATABASE_PATH", ":memory:")
os.environ.setdefault("EMAIL_SCHEDULER_ENABLED", "false")

from app.main import app  # noqa: E402


def main() -> None:
    output_path = BACKEND_DIR / "openapi.json"
    schema = app.openapi()
    output_path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
    print(f"Exported OpenAPI schema ({len(schema.get('components', {}).get('schemas', {}))} schemas) to {output_path}")


if __name__ == "__main__":
    main()
