"""Acceptance tests for the Level 3 AP Invoice Agent (one test per criterion + extras).
Run:  python -m pytest -v
"""
import json
from decimal import Decimal

from app.agents.matching import RULES
from app.context import get_kb
from app.erp import seed
from app.mcp_client import ToolRefused, get_client
from app.security import make_token


# ----------------------------------------------------------------- acceptance criteria
def test_AC1_clean_invoice_is_ready_for_approval_citing_policy(upload):
    c = upload("01_clean_digital_match.pdf")
    assert c["verdict"] == "READY_FOR_APPROVAL"
    assert all(k["status"] == "pass" for k in c["checks"])
    for rule in ("AP-POL-001 §3.1", "AP-POL-001 §3.2", "AP-POL-001 §3.3", "AP-POL-001 §3.4"):
        assert rule in c["summary"], rule
    quotes = " ".join(q for x in c["citations"] for q in x["quotes"])
    assert "within 2%" in quotes                      # the retrieved price-tolerance rule text
    assert c["status"] == "awaiting_approval" and c["proposed_change"]["status"] == "approved"


def test_AC2_price_5pct_over_goes_on_hold_quoting_po_line_and_contract_price(upload):
    c = upload("02_price_5pct_over.pdf")
    assert c["verdict"] == "ON_HOLD"
    reason = next(r for r in c["exceptions"]["reasons"] if r["kind"] == "price")
    t = reason["text"]
    assert "+5.00%" in t
    assert "PO-1002 line 1" in t and "unit price 4.20" in t            # the PO line
    assert "BOLT-M8 | M8 Bolt Box | USD 4.20 per unit" in t           # the contract price, quoted
    assert any(x.startswith("CON-SUP-001") for x in reason["cites"])   # contract cited
    assert "AP-POL-001 §3.2" in reason["cites"]
    assert any(s["cite"] == "AP-POL-001 §4.1" for s in c["exceptions"]["next_steps"])
    bad = [l for l in c["line_results"] if l["issues"]]
    assert [l["item_code"] for l in bad] == ["BOLT-M8"]                # only the 5% line is flagged


def test_AC3_same_invoice_uploaded_twice_is_flagged_duplicate(upload):
    first = upload("01_clean_digital_match.pdf")
    second = upload("01_clean_digital_match.pdf")
    assert first["verdict"] == "READY_FOR_APPROVAL"
    assert second["verdict"] == "DUPLICATE"
    assert "identical file" in second["summary"] or "same supplier" in second["summary"]
    assert second["proposed_change"] is None                          # nothing may be written for a duplicate
    # a re-typed copy (different file bytes, same invoice number) is caught too
    third = upload("03_duplicate_of_01.pdf")
    assert third["verdict"] == "DUPLICATE" and "same supplier and invoice number" in third["summary"]


def test_AC3b_duplicate_of_an_invoice_already_in_the_erp(upload, decide):
    c1 = upload("01_clean_digital_match.pdf")
    assert decide(c1["id"], "approve", "Manager").status_code == 200
    dup = upload("03_duplicate_of_01.pdf")
    assert dup["verdict"] == "DUPLICATE"
    assert "ERP record ERP-INV-0001" in dup["summary"]


def test_AC4_scanned_3_page_invoice_every_line_extracted_and_totals_add_up(upload):
    c = upload("04_scanned_3page.pdf")
    e = c["extraction"]
    assert e["file_kind"] == "scanned_pdf" and e["n_pages"] == 3 and e["page_sources"] == ["ocr"]
    lines = e["lines"]
    expected = seed.packaging_items()
    assert len(lines) == 32 == len(expected)
    assert {l["page"] for l in lines} == {1, 2, 3}
    for got, (code, desc, qty, price) in zip(lines, expected):
        assert got["item_code"] == code and got["qty"] == qty and abs(got["unit_price"] - price) < 1e-9
    total_lines = sum(Decimal(str(l["line_total"])) for l in lines)
    assert total_lines == Decimal(str(e["subtotal"]))
    assert Decimal(str(e["subtotal"])) + Decimal(str(e["tax"])) == Decimal(str(e["total"]))
    assert c["verdict"] == "READY_FOR_APPROVAL"


def test_AC5_approval_needs_manager_and_is_audited(upload, decide, audit_of, client):
    c = upload("01_clean_digital_match.pdf")
    r = decide(c["id"], "approve", "Analyst", actor="ann.analyst")
    assert r.status_code == 403
    after = client.get(f"/api/cases/{c['id']}", headers={"X-Role": "Analyst"}).get_json()
    assert after["status"] == "awaiting_approval"                      # nothing changed
    assert get_client().call("list_invoices", {"role": "Manager"})["invoices"] == []
    r = decide(c["id"], "approve", "Manager", actor="mia.manager")
    assert r.status_code == 200 and r.get_json()["status"] == "approved"
    inv = get_client().call("list_invoices", {"role": "Manager"})["invoices"]
    assert len(inv) == 1 and inv[0]["status"] == "approved" and inv[0]["created_by"] == "mia.manager"
    log = audit_of(c["id"])
    denied = [a for a in log if a["kind"] == "denied"]
    approved = [a for a in log if a["kind"] == "approval"]
    assert denied and denied[0]["role"] == "Analyst" and denied[0]["actor"] == "ann.analyst"
    assert approved and approved[0]["role"] == "Manager" and approved[0]["actor"] == "mia.manager"


# ----------------------------------------------------------------- other required behaviours
def test_tools_refuse_by_themselves_even_if_the_web_layer_is_bypassed():
    erp = get_client()
    inv = {"supplier_id": "SUP-001", "invoice_number": "X-1", "lines": []}
    tok = make_token("C-9", "create_invoice:approved", "mallory")
    # Analyst role: refused
    try:
        erp.call("create_invoice", {"role": "Analyst", "actor": "mallory", "approval_token": tok,
                                    "case_id": "C-9", "status": "approved", "invoice": inv})
        raise AssertionError("Analyst write should have been refused")
    except ToolRefused as e:
        assert "REFUSED" in str(e)
    # Manager role but no / wrong approval token: refused
    for bad in ("", "deadbeef", make_token("C-OTHER", "create_invoice:approved", "mallory")):
        try:
            erp.call("create_invoice", {"role": "Manager", "actor": "mallory", "approval_token": bad,
                                        "case_id": "C-9", "status": "approved", "invoice": inv})
            raise AssertionError("write without a valid human approval should have been refused")
        except ToolRefused as e:
            assert "REFUSED" in str(e)
    assert erp.call("list_invoices", {"role": "Manager"})["invoices"] == []


def test_agents_never_write_to_the_erp_before_approval(upload):
    for f in ("01_clean_digital_match.pdf", "02_price_5pct_over.pdf"):
        assert upload(f)["status"] == "awaiting_approval"
    assert get_client().call("list_invoices", {"role": "Manager"})["invoices"] == []


def test_reject_writes_nothing_and_allows_resubmission(upload, decide):
    c = upload("01_clean_digital_match.pdf")
    assert decide(c["id"], "reject", "Manager").get_json()["status"] == "rejected"
    assert get_client().call("list_invoices", {"role": "Manager"})["invoices"] == []
    assert upload("01_clean_digital_match.pdf")["verdict"] == "READY_FOR_APPROVAL"   # rejected one doesn't count


def test_personal_data_is_masked_in_the_audit_log(upload, decide, audit_of):
    c = upload("01_clean_digital_match.pdf")
    decide(c["id"], "approve", "Manager")
    blob = json.dumps(audit_of())
    for pii in ("Jane", "Whitfield", "555-014-2288", "5550142288", "4417123456789", "jane.whitfield"):
        assert pii not in blob, f"{pii} leaked into the audit log"
    assert "J*** W***" in blob                                         # masked, not just absent


def test_audit_log_records_agent_steps_tool_calls_and_retrievals(upload, audit_of):
    c = upload("02_price_5pct_over.pdf")
    log = audit_of(c["id"])
    kinds = {a["kind"] for a in log}
    assert {"system", "supervisor", "agent", "tool_call", "retrieval"} <= kinds
    agents = {a["agent"] for a in log}
    assert {"Intake agent", "Matching agent", "Exceptions agent", "Supervisor"} <= agents
    tools = {a["detail"].get("tool") for a in log if a["kind"] == "tool_call"}
    assert {"get_purchase_order", "get_goods_receipts", "find_invoices", "get_supplier"} <= tools


def test_photographed_invoice_is_read_and_payment_terms_difference_is_noted(upload):
    c = upload("05_photo_invoice.jpg")
    assert c["extraction"]["file_kind"] == "photo" and len(c["extraction"]["lines"]) == 5
    assert c["verdict"] == "READY_FOR_APPROVAL"
    terms = next(k for k in c["checks"] if k["id"] == "terms")
    assert terms["status"] == "warn" and "Net 45" in terms["detail"]   # contract says Net 45, invoice Net 30


def test_quantity_billed_above_received_is_held(upload):
    c = upload("06_quantity_over_received.pdf")
    assert c["verdict"] == "ON_HOLD"
    t = next(r for r in c["exceptions"]["reasons"] if r["kind"] == "quantity")["text"]
    assert "ordered 100" in t and "80 received" in t


def test_maths_error_is_caught_line_by_line(upload):
    c = upload("07_math_error.pdf")
    assert c["verdict"] == "ON_HOLD"
    t = next(r for r in c["exceptions"]["reasons"] if r["kind"] == "arithmetic")["text"]
    assert "30 × 8.00 = 240.00" in t and "250.00" in t


def test_unknown_po_is_held(upload):
    c = upload("08_unknown_po.pdf")
    assert c["verdict"] == "ON_HOLD" and "PO-9999" in c["summary"]
    assert c["proposed_change"]["status"] == "on_hold"      # supplier found from the header; hold can be recorded


def test_hold_can_be_recorded_in_erp_after_manager_approval(upload, decide):
    c = upload("02_price_5pct_over.pdf")
    assert c["proposed_change"]["status"] == "on_hold"
    assert decide(c["id"], "approve", "Manager").get_json()["status"] == "on_hold_recorded"
    inv = get_client().call("list_invoices", {"role": "Manager"})["invoices"]
    assert inv[0]["status"] == "on_hold"


def test_unsupported_file_is_rejected_cleanly(client):
    import io
    r = client.post("/api/cases", data={"file": (io.BytesIO(b"hello"), "notes.txt")}, headers={"X-Role": "Analyst"})
    assert r.status_code == 200
    assert r.get_json()["verdict"] == "NEEDS_REVIEW"


def test_every_policy_query_retrieves_the_intended_section():
    expected = {"match": "3.1", "price": "3.2", "quantity": "3.3", "arithmetic": "3.4",
                "duplicate": "3.5", "terms": "5.2", "po_unknown": "4.4"}
    kb = get_kb()
    for key, section in expected.items():
        assert kb.search(RULES[key], k=1, doc_type="policy")[0]["section"] == section, key
