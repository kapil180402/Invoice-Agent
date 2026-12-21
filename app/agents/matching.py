"""Matching agent: 3-way match (invoice vs purchase order vs goods receipt), tolerance rules,
duplicate detection and line-by-line arithmetic. Every rule is retrieved from the policy
(RAG) and cited; every ERP read goes through the ERP MCP server."""
import difflib
import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from app import config, store
from app.rag.kb import find_price_line, find_terms

NAME = "Matching agent"
D = Decimal
TOL = D(config.PRICE_TOLERANCE_PCT)
CENT = D(config.MONEY_CENT)
LEGAL = {"ltd", "limited", "co", "inc", "llc", "corp", "company", "plc", "the"}

# (retrieval query, section we expect to come back - checked by the tests)
RULES = {
    "match": "three-way match invoice purchase order goods receipt ready for approval",
    "price": "unit price within 2% tolerance of purchase order price",
    "quantity": "invoiced quantity must equal quantity received no tolerance",
    "arithmetic": "line total equals quantity multiplied by unit price subtotal tax total arithmetic",
    "duplicate": "duplicate invoice same supplier same invoice number",
    "terms": "payment terms due date calculated from invoice date contract",
    "po_unknown": "unknown purchase order supplier mismatch",
}


def q2(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def _tokens(name: str):
    return [t for t in re.findall(r"[a-z0-9]+", name.lower()) if t not in LEGAL]


def supplier_name_matches(supplier_name: str, header_text: str) -> bool:
    """Fuzzy: are (almost) all the words of the supplier's name present in the invoice header?"""
    want, have = _tokens(supplier_name), re.findall(r"[a-z0-9]+", header_text.lower())
    if not want:
        return False
    hit = sum(1 for w in want if difflib.get_close_matches(w, have, n=1, cutoff=0.8))
    return hit / len(want) >= 0.75


def _parse_date(s):
    if not s:
        return None
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})$", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.match(r"(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})$", s)
    if m:
        y = int(m[3]) + (2000 if int(m[3]) < 100 else 0)
        return date(y, int(m[2]), int(m[1]))
    return None


class MatchingAgent:
    name = NAME

    def rule(self, ctx, key: str) -> str:
        """Retrieve the policy rule for this check (RAG) and register it as a citation."""
        hit = ctx.retrieve(NAME, RULES[key], k=1, doc_type="policy")[0]
        return ctx.cite(hit)

    # ------------------------------------------------------------------------------------------
    def run(self, ctx, ext: dict) -> dict:
        checks, lines_out = [], []
        po_no = ext.get("po_number")
        ctx.step(NAME, f"Starting 3-way match for invoice {ext.get('invoice_number')} against {po_no}")

        # ---- 1. purchase order + supplier -------------------------------------------------
        po = ctx.tool(NAME, "get_purchase_order", po_number=po_no) if po_no else {"found": False}
        supplier = None
        if po["found"]:
            supplier = ctx.tool(NAME, "get_supplier", supplier_id=po["po"]["supplier_id"])["supplier"]
        c_match, c_po = self.rule(ctx, "match"), self.rule(ctx, "po_unknown")
        if po["found"]:
            checks.append({"id": "po_found", "title": "Purchase order exists", "status": "pass",
                           "detail": f"{po_no} found in the ERP ({len(po['lines'])} line(s)).", "cites": [c_match]})
        else:
            checks.append({"id": "po_found", "title": "Purchase order exists", "status": "fail",
                           "kind": "po_unknown", "cites": [c_po],
                           "detail": f"Purchase order '{po_no or 'none on invoice'}' was not found in the ERP."})
            # try to find the supplier from the invoice header so we can still do the duplicate check
            for s in ctx.tool(NAME, "list_suppliers")["suppliers"]:
                if supplier_name_matches(s["name"], ext.get("header_text", "")):
                    supplier = s
                    break

        if po["found"] and supplier:
            ok = supplier_name_matches(supplier["name"], ext.get("header_text", ""))
            checks.append({"id": "supplier", "title": "Supplier on invoice matches the PO supplier",
                           "status": "pass" if ok else "fail", "kind": "supplier", "cites": [c_po],
                           "detail": (f"Invoice header names {supplier['name']}." if ok else
                                      f"PO {po_no} belongs to {supplier['name']}, but that name was not found "
                                      f"on the invoice.")})

        sid = supplier["supplier_id"] if supplier else ""

        # ---- 2. duplicates (ERP records + earlier uploads) ----------------------------------
        c_dup = self.rule(ctx, "duplicate")
        dup = {"exact": False, "suspected": False, "matches": []}
        if sid and ext.get("invoice_number"):
            for inv in ctx.tool(NAME, "find_invoices", supplier_id=sid,
                                invoice_number=ext["invoice_number"])["invoices"]:
                dup["exact"] = True
                dup["matches"].append(f"ERP record {inv['invoice_id']} (status {inv['status']})")
        for p in store.find_prior(sid, ext.get("invoice_number"), ext.get("fingerprint"), ctx.case_id):
            dup["exact"] = True
            how = "identical file" if p["same_file"] else "same supplier and invoice number"
            dup["matches"].append(f"earlier upload {p['id']} ('{p['filename']}', {how})")
        if not dup["exact"] and sid and po_no and ext.get("total") is not None:
            for inv in ctx.tool(NAME, "find_invoices", supplier_id=sid, po_number=po_no)["invoices"]:
                if inv["invoice_number"] != ext.get("invoice_number") \
                        and D(str(inv["total"])) == ext["total"] and inv["invoice_date"] == ext.get("invoice_date"):
                    dup["suspected"] = True
                    dup["matches"].append(f"ERP record {inv['invoice_id']} has the same PO, date and total "
                                          f"but invoice number {inv['invoice_number']}")
        if dup["exact"]:
            checks.append({"id": "duplicate", "title": "Not a duplicate", "status": "fail", "kind": "duplicate",
                           "cites": [c_dup], "detail": "DUPLICATE: " + "; ".join(dup["matches"])})
        elif dup["suspected"]:
            checks.append({"id": "duplicate", "title": "Not a duplicate", "status": "fail",
                           "kind": "suspected_duplicate", "cites": [c_dup],
                           "detail": "SUSPECTED DUPLICATE: " + "; ".join(dup["matches"])})
        else:
            checks.append({"id": "duplicate", "title": "Not a duplicate", "status": "pass", "cites": [c_dup],
                           "detail": "No earlier invoice with this supplier and invoice number, and no "
                                     "look-alike (same PO, date and total)."})

        # an exact duplicate needs no further analysis
        if dup["exact"]:
            ctx.step(NAME, "Duplicate detected - stopping the match: " + "; ".join(dup["matches"]))
            return self._result(ext, po, supplier, checks, lines_out, dup, None, "DUPLICATE")

        # ---- 3. line-by-line match ---------------------------------------------------------
        terms_info = None
        if po["found"]:
            gr = ctx.tool(NAME, "get_goods_receipts", po_number=po_no)
            received = gr["received_by_item"]
            already = {}
            for inv in ctx.tool(NAME, "find_invoices", po_number=po_no)["invoices"]:
                if inv["status"] in ("approved", "paid"):
                    for ln in inv["lines"]:
                        already[ln["item_code"]] = already.get(ln["item_code"], 0) + ln["qty"]
            po_lines = {ln["item_code"].upper(): ln for ln in po["lines"]}
            c_price, c_qty = self.rule(ctx, "price"), self.rule(ctx, "quantity")
            c_math = self.rule(ctx, "arithmetic")

            for ln in ext["lines"]:
                code = ln["item_code"]
                r = {"line_no": ln["line_no"], "page": ln["page"], "item_code": code,
                     "description": ln["description"], "inv_qty": ln["qty"], "inv_price": ln["unit_price"],
                     "inv_total": ln["line_total"], "issues": []}
                pl = po_lines.get(code)
                if not pl:
                    r.update(on_po=False, price_ok=False, qty_ok=False)
                    r["issues"].append("not_on_po")
                else:
                    po_price, po_qty = D(str(pl["unit_price"])), D(str(pl["qty"]))
                    rec = D(str(received.get(code, 0)))
                    inv_before = D(str(already.get(code, 0)))
                    billable = rec - inv_before
                    var = ((ln["unit_price"] - po_price) / po_price * 100).quantize(CENT, ROUND_HALF_UP)
                    r.update(on_po=True, po_line_no=pl["line_no"], po_qty=po_qty, po_price=po_price,
                             received=rec, already_invoiced=inv_before, billable=billable, price_var_pct=var,
                             price_ok=abs(var) <= TOL, qty_ok=(ln["qty"] == billable and ln["qty"] <= po_qty))
                    # contract price (retrieved)
                    hits = ctx.retrieve(NAME, f"agreed unit price {code} {ln['description']} contract",
                                        k=3, doc_type="contract", supplier_id=sid)
                    found = find_price_line(hits, code)
                    if found:
                        cprice, quote, ccite = found
                        hit = next(h for h in hits if h["cite"] == ccite and code.lower() in h["text"].lower())
                        r.update(contract_price=cprice, contract_quote=quote,
                                 contract_cite=ctx.cite(hit, quote=f"{quote}"))
                        cvar = ((ln["unit_price"] - cprice) / cprice * 100).quantize(CENT, ROUND_HALF_UP)
                        r["contract_var_pct"] = cvar
                        if abs(cvar) > TOL:
                            r["price_ok"] = False
                    else:
                        r["contract_price"] = None
                    if not r["price_ok"]:
                        r["issues"].append("price")
                    if not r["qty_ok"]:
                        r["issues"].append("quantity")
                expected = q2(ln["qty"] * ln["unit_price"])
                r["expected_total"] = expected
                r["math_ok"] = abs(expected - ln["line_total"]) <= CENT
                if not r["math_ok"]:
                    r["issues"].append("arithmetic")
                lines_out.append(r)

            # -- aggregate checks
            def agg(cid, title, issue, cite, ok_text, fail_text):
                bad = [x for x in lines_out if issue in x["issues"]]
                checks.append({"id": cid, "title": title, "status": "fail" if bad else "pass", "kind": issue,
                               "cites": [cite], "bad_lines": [x["line_no"] for x in bad],
                               "detail": fail_text.format(n=len(bad), lines=", ".join(str(x["line_no"]) for x in bad))
                               if bad else ok_text.format(n=len(lines_out))})

            agg("lines_on_po", "Every invoice line is on the PO", "not_on_po", c_match,
                "All {n} line(s) are on the purchase order.", "{n} line(s) not on the PO: line {lines}.")
            agg("price", "Unit prices within 2% of PO (and contract)", "price", c_price,
                "All {n} line price(s) are within the 2% tolerance of the PO price and agree with the contract.",
                "{n} line(s) outside tolerance: line {lines}.")
            agg("quantity", "Quantities equal goods received", "quantity", c_qty,
                "All {n} line quantity(ies) equal the quantity received on the goods receipts.",
                "{n} line(s) with a quantity mismatch: line {lines}.")

            # -- arithmetic (line by line + totals)
            math_bad = [x for x in lines_out if "arithmetic" in x["issues"]]
            sum_lines = sum((l["line_total"] for l in ext["lines"]), D("0"))
            total_problems = []
            if ext.get("subtotal") is not None and abs(sum_lines - ext["subtotal"]) > CENT:
                total_problems.append(f"sum of line totals {sum_lines} ≠ subtotal {ext['subtotal']}")
            if ext.get("subtotal") is not None and ext.get("total") is not None:
                exp_total = ext["subtotal"] + (ext.get("tax") or D("0"))
                if abs(exp_total - ext["total"]) > CENT:
                    total_problems.append(f"subtotal {ext['subtotal']} + tax {ext.get('tax') or 0} "
                                          f"≠ total {ext['total']}")
            if ext.get("subtotal") is None:
                total_problems.append("subtotal could not be read")
            bad_math = bool(math_bad or total_problems)
            checks.append({"id": "arithmetic", "title": "Invoice arithmetic is correct (line by line)",
                           "status": "fail" if bad_math else "pass", "kind": "arithmetic", "cites": [c_math],
                           "bad_lines": [x["line_no"] for x in math_bad], "total_problems": total_problems,
                           "detail": ("; ".join([f"line {x['line_no']}: {x['inv_qty']} × {x['inv_price']} = "
                                                 f"{x['expected_total']}, invoice says {x['inv_total']}"
                                                 for x in math_bad] + total_problems)
                                      if bad_math else
                                      f"All {len(lines_out)} line totals = qty × price; lines add up to the subtotal "
                                      f"({sum_lines}); subtotal + tax = total ({ext.get('total')}).")})

            # -- payment terms (warning only)
            if supplier:
                hits = ctx.retrieve(NAME, "payment terms Net days", k=2, doc_type="contract", supplier_id=sid)
                t = find_terms(hits)
                c_terms = self.rule(ctx, "terms")
                if t:
                    terms, days, quote, ccite = t
                    ctx.cite(next(h for h in hits if h["cite"] == ccite), quote=quote)
                    d0 = _parse_date(ext.get("invoice_date"))
                    due = (d0 + timedelta(days=days)).isoformat() if d0 else None
                    inv_terms = (ext.get("payment_terms") or "").strip()
                    same = re.sub(r"\s+", "", inv_terms.lower()) == re.sub(r"\s+", "", terms.lower())
                    terms_info = {"contract_terms": terms, "invoice_terms": inv_terms, "due_date": due,
                                  "contract_cite": ccite}
                    checks.append({"id": "terms", "title": "Payment terms agree with the contract",
                                   "status": "pass" if same else "warn", "cites": [c_terms, ccite],
                                   "detail": (f"Contract terms {terms}; due date {due}." if same else
                                              f"Invoice says '{inv_terms or 'nothing'}' but the contract says "
                                              f"'{terms}'. Contract terms apply: due date {due}.")})

        verdict = "ON_HOLD" if any(c["status"] == "fail" for c in checks) else "READY_FOR_APPROVAL"
        fails = [c["id"] for c in checks if c["status"] == "fail"]
        ctx.step(NAME, f"Match finished: {len(lines_out)} line(s) checked, "
                       + (f"failed checks: {', '.join(fails)}" if fails else "all checks passed"),
                 {"checks": {c["id"]: c["status"] for c in checks}})
        return self._result(ext, po, supplier, checks, lines_out, dup, terms_info, verdict)

    @staticmethod
    def _result(ext, po, supplier, checks, lines, dup, terms, verdict):
        return {"verdict": verdict, "po": po.get("po") if po.get("found") else None, "supplier": supplier,
                "checks": checks, "line_results": lines, "duplicate": dup, "terms": terms}
