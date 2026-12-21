"""Flask web app: JSON API + one HTML page. The role and user id are sent by the page on every
request (X-Role / X-Actor headers); the service layer and the ERP tools enforce what each role
may do."""
import tempfile
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from app import audit, config, service, store
from app.rbac import PERMISSIONS, ROLES, PermissionDenied


def create_app() -> Flask:
    service.init()
    app = Flask(__name__, template_folder=str(Path(__file__).parent / "templates"))
    app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

    def who():
        role = request.headers.get("X-Role", "Analyst")
        actor = (request.headers.get("X-Actor") or "demo.user").strip()[:40] or "demo.user"
        service.check_role(role)
        return role, actor

    @app.errorhandler(PermissionDenied)
    def denied(e):
        return jsonify(error=str(e), kind="permission_denied"), 403

    @app.errorhandler(LookupError)
    def not_found(e):
        return jsonify(error=str(e)), 404

    @app.errorhandler(ValueError)
    def bad(e):
        return jsonify(error=str(e)), 400

    @app.get("/")
    def index():
        return render_template("index.html", roles=ROLES, permissions={r: sorted(p) for r, p in PERMISSIONS.items()})

    @app.get("/api/samples")
    def samples():
        files = sorted(p.name for p in config.SAMPLES_DIR.iterdir() if p.suffix.lower() in
                       (".pdf", ".jpg", ".jpeg", ".png"))
        return jsonify(samples=files)

    @app.post("/api/cases")
    def upload():
        role, actor = who()
        sample = request.form.get("sample")
        if sample:                                           # one of the bundled sample invoices
            path = (config.SAMPLES_DIR / Path(sample).name)
            if not path.exists():
                raise LookupError("Unknown sample file.")
            return jsonify(service.analyze_file(path, path.name, role, actor))
        f = request.files.get("file")
        if not f or not f.filename:
            raise ValueError("Choose an invoice file (PDF, JPG or PNG) first.")
        name = Path(f.filename).name
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / name
            f.save(p)
            return jsonify(service.analyze_file(p, name, role, actor))

    @app.get("/api/cases")
    def cases():
        who()
        return jsonify(cases=store.list_cases())

    @app.get("/api/cases/<case_id>")
    def case(case_id):
        who()
        c = store.get(case_id)
        if not c:
            raise LookupError(f"Case {case_id} not found.")
        return jsonify(c)

    @app.post("/api/cases/<case_id>/decision")
    def decision(case_id):
        role, actor = who()
        body = request.get_json(silent=True) or {}
        return jsonify(service.decide(case_id, body.get("decision", ""), role, actor))

    @app.get("/api/audit")
    def audit_log():
        who()
        return jsonify(audit=audit.read(request.args.get("case_id", "")))

    @app.get("/api/erp")
    def erp():
        role, actor = who()
        return jsonify(service.erp_overview(role, actor))

    @app.post("/api/reset")
    def reset():
        who()
        service.reset()
        return jsonify(ok=True)

    return app
