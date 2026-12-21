"""Central settings. Everything lives under DATA_DIR so tests can use a temp folder."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("AP_DATA_DIR", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR = DATA_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

ERP_DB = DATA_DIR / "erp.db"      # the (mock) system of record - only the MCP server touches it
APP_DB = DATA_DIR / "app.db"      # cases + audit log for this application
DOCS_DIR = BASE_DIR / "app" / "rag" / "docs"
SAMPLES_DIR = BASE_DIR / "samples"

# Policy numbers (the *source of truth* is the policy text in rag/docs; these are
# only used to compute things, and the policy section is always retrieved and cited).
PRICE_TOLERANCE_PCT = 2          # AP-POL-001 section 3.2
MONEY_CENT = "0.01"              # arithmetic is checked to the cent (section 3.4)

SECRET_FILE = DATA_DIR / ".approval_secret"


def get_secret() -> bytes:
    """Secret used to sign approval tokens. Only the approval endpoint can mint one."""
    env = os.environ.get("AP_APPROVAL_SECRET")
    if env:
        return env.encode()
    if not SECRET_FILE.exists():
        import secrets
        SECRET_FILE.write_text(secrets.token_hex(32))
    return SECRET_FILE.read_text().strip().encode()
