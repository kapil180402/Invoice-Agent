"""Supervisor: decides which agent works on the invoice next, and assembles the final case."""
from pathlib import Path

from app.agents.exceptions import ExceptionsAgent
from app.agents.intake import IntakeAgent
from app.agents.matching import MatchingAgent
from app import llm_explain
from app.util import jsonable

NAME = "Supervisor"


def _proposed_change(verdict, ext, match):
    """What the agents WANT to write to the ERP. Nothing is written until a Manager approves."""
    if verdict not in ("READY_FOR_APPROVAL", "ON_HOLD") or not match or not match.get("supplier"):
        return None
    status = "approved" if verdict == "READY_FOR_APPROVAL" else "on_hold"
    label = ("Create the invoice record in the ERP and mark it APPROVED" if status == "approved"
             else "Create the invoice record in the ERP and mark it ON HOLD")
    return {"tool": "create_invoice", "status": status, "label": label,
            "invoice_number": ext["invoice_number"], "supplier_id": match["supplier"]["supplier_id"],
            "after": {"invoice_number": ext["invoice_number"], "status": status,
                      "po_number": ext["po_number"], "total": ext.get("total")},
            "before": None}


class Supervisor:
    def __init__(self):
        self.intake, self.matching, self.exceptions = IntakeAgent(), MatchingAgent(), ExceptionsAgent()

    def route(self, ctx, to: str, why: str):
        ctx.log("supervisor", NAME, f"Route to {to}: {why}")
        ctx.steps.append({"agent": NAME, "summary": f"Route to {to}: {why}"})

    def process(self, ctx, path: Path, filename: str) -> dict:
        self.route(ctx, self.intake.name, "new invoice uploaded")
        ext = self.intake.run(ctx, path)

        match, exc = None, None
        if ext["missing_fields"]:
            verdict = "NEEDS_REVIEW"
            self.route(ctx, self.exceptions.name, f"invoice incomplete ({', '.join(ext['missing_fields'])})")
        else:
            self.route(ctx, self.matching.name, "all required fields extracted")
            match = self.matching.run(ctx, ext)
            verdict = match["verdict"]
            if verdict != "READY_FOR_APPROVAL":
                self.route(ctx, self.exceptions.name, f"match result is {verdict}")
        if verdict != "READY_FOR_APPROVAL":
            exc = self.exceptions.run(ctx, ext, match, verdict)
            note = llm_explain.explain(exc)          # optional; None unless a key is set
            if note:
                exc["ai_explanation"] = note
                ctx.step("Exceptions agent", "Plain-language explanation written by an AI model (facts unchanged)", {})
        else:
            self.route(ctx, "Manager approval", "no exceptions: waiting for a Manager to approve the ERP update")

        summary = self._summary(ctx, ext, match, exc, verdict)
        change = _proposed_change(verdict, ext, match)
        status = "awaiting_approval" if change else "no_action"
        ctx.log("supervisor", NAME, f"Verdict {verdict}; status {status}",
                {"verdict": verdict, "proposed_change": change})

        public_ext = {k: v for k, v in ext.items() if k not in ("header_text",)}
        case = {
            "id": ctx.case_id, "filename": filename, "role": ctx.role, "actor": ctx.actor,
            "fingerprint": ext["fingerprint"], "invoice_number": ext.get("invoice_number"),
            "supplier_id": (match or {}).get("supplier", {}) and match["supplier"]["supplier_id"] or None,
            "supplier_name": (match or {}).get("supplier", {}) and match["supplier"]["name"] or None,
            "verdict": verdict, "status": status, "summary": summary, "extraction": public_ext,
            "checks": (match or {}).get("checks", []), "line_results": (match or {}).get("line_results", []),
            "duplicate": (match or {}).get("duplicate"), "terms": (match or {}).get("terms"),
            "exceptions": exc, "proposed_change": change, "decision": None,
            "citations": list(ctx.citations.values()), "steps": ctx.steps,
        }
        return jsonable(case)

    @staticmethod
    def _summary(ctx, ext, match, exc, verdict):
        n = ext.get("invoice_number") or "invoice"
        if verdict == "READY_FOR_APPROVAL":
            lines = match["line_results"]
            rule = {c["id"]: c["cites"][0] for c in match["checks"]}
            return (f"READY FOR APPROVAL: {n} matches {ext['po_number']} and its goods receipts (three-way match, "
                    f"{rule['po_found']}). All {len(lines)} line(s) are within the 2% price tolerance "
                    f"({rule['price']}), quantities equal what was received ({rule['quantity']}) and the "
                    f"arithmetic is correct ({rule['arithmetic']}). Not a duplicate ({rule['duplicate']}).")
        if verdict == "DUPLICATE":
            return f"DUPLICATE: {n} has already been seen. {exc['reasons'][0]['text'].removeprefix('Duplicate: ')}"
        if verdict == "NEEDS_REVIEW":
            return f"NEEDS REVIEW: {n} could not be fully read. {exc['reasons'][0]['text']}"
        return f"ON HOLD: {n} failed {len(exc['reasons'])} check(s). First issue: {exc['reasons'][0]['text']}"