import os
import tempfile

# Must happen before any `app` module is imported: tests use their own throw-away data folder.
os.environ["AP_DATA_DIR"] = tempfile.mkdtemp(prefix="ap_test_")

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import service  # noqa: E402
from app.web.server import create_app  # noqa: E402

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture(scope="session")
def app():
    return create_app()


@pytest.fixture(autouse=True)
def fresh(app):
    service.reset()
    yield


@pytest.fixture
def client(app):
    return app.test_client()


def _h(role, actor="tester"):
    return {"X-Role": role, "X-Actor": actor}


@pytest.fixture
def upload(client):
    def go(sample, role="Analyst", actor="tester"):
        r = client.post("/api/cases", data={"sample": sample}, headers=_h(role, actor))
        assert r.status_code == 200, r.get_json()
        return r.get_json()
    return go


@pytest.fixture
def decide(client):
    def go(case_id, decision, role, actor="tester"):
        return client.post(f"/api/cases/{case_id}/decision", json={"decision": decision}, headers=_h(role, actor))
    return go


@pytest.fixture
def audit_of(client):
    def go(case_id=""):
        return client.get("/api/audit" + (f"?case_id={case_id}" if case_id else ""), headers=_h("Analyst")).get_json()["audit"]
    return go
