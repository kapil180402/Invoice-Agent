"""Exceptions agent: explains WHY an invoice cannot go forward and proposes next steps.
Reasons quote the PO line, the contract price and the policy rule; next steps are taken from the
'Action:' line of the retrieved exception policy (RAG), so they are cited too."""
import re

NAME = "Exceptions agent"

# kind of problem -> query that retrieves the matching exception procedure
ACTION_QUERIES = {
    "price": "price variance exception action hold procurement",
    "quantity": "quantity variance exception action hold warehouse credit note",
    "arithmetic": "arithmetic error exception action corrected invoice",
    "duplicate": "duplicate invoice exception action do not process",
    "suspected_duplicate": "duplicate invoice exception action do not process",
    "po_unknown": "unknown purchase order supplier mismatch action",
    "supplier": "unknown purchase order supplier mismatch action",
    "not_on_po": "unknown purchase order supplier mismatch action",
    "incomplete": "unreadable or incomplete invoice action clearer copy",
}


def _f(x, places=2):
    return f"{float(x):,.{places}f}"


def _q(x):
    x = float(x)
    return f"{x:g}"


class ExceptionsAgent:
    name = NAME

    def run(self, ctx, ext: dict, match: dict | None, verdict: str) -> dict:
        reasons, kinds = [], []

        if match is None:                                 # unreadable / incomplete invoice
            miss = ", ".join(ext.get("missing_fields") or ["required data"])
            reasons.append({"kind": "incomplete", "cites": [],
                            "text": f"The invoice could not be read completely. Missing: {miss}. "
                                    f"(Read as {ext.get('read_method')}, OCR confidence "
                                    f"{ext.get('ocr_confidence', 0):.0%}.) Values are never guessed."})
            kinds.append("incomplete")
        else:
            for c in match["checks"]:
                if c["status"] != "fail":
                    continue
                kind = c.get("kind", c["id"])
                if kind == "price":
                    for x in match["line_results"]:
                        if "price" not in x["issues"]:
                            continue
                        po = ext["po_number"]
                        t = (f"Line {x['line_no']} ({x['item_code']} {x['description']}): invoiced unit price "
                             f"{_f(x['inv_price'])} is {x['price_var_pct']:+}% against PO {po} line "
                             f"{x['po_line_no']} ({x['item_code']}, qty {_q(x['po_qty'])}, unit price "
                             f"{_f(x['po_price'])}); the tolerance is ±2%.")
                        if x.get("contract_price") is not None:
                            t += (f" Contract price [{x['contract_cite']}]: \"{x['contract_quote']}\" "
                                  f"(invoice is {x['contract_var_pct']:+}% vs contract).")
                        reasons.append({"kind": "price", "cites": c["cites"] + [x.get("contract_cite")], "text": t})
                elif kind == "quantity":
                    for x in match["line_results"]:
                        if "quantity" not in x["issues"]:
                            continue
                        t = (f"Line {x['line_no']} ({x['item_code']}): invoiced quantity {_q(x['inv_qty'])}, but PO "
                             f"{ext['po_number']} line {x['po_line_no']} ordered {_q(x['po_qty'])} and goods receipts "
                             f"show {_q(x['received'])} received"
                             + (f" ({_q(x['already_invoiced'])} already invoiced)" if x['already_invoiced'] else "")
                             + f". Billable quantity is {_q(x['billable'])}; there is no tolerance on quantity.")
                        reasons.append({"kind": "quantity", "cites": c["cites"], "text": t})
                elif kind == "arithmetic":
                    reasons.append({"kind": "arithmetic", "cites": c["cites"],
                                    "text": "Arithmetic error: " + c["detail"] + "."})
                elif kind == "not_on_po":
                    for x in match["line_results"]:
                        if "not_on_po" in x["issues"]:
                            reasons.append({"kind": "not_on_po", "cites": c["cites"],
                                            "text": f"Line {x['line_no']} ({x['item_code']} {x['description']}) "
                                                    f"is not on PO {ext['po_number']}."})
                else:                                    # duplicate, po_unknown, supplier ...
                    text = re.sub(r"^(SUSPECTED )?DUPLICATE:\s*", lambda m: "Suspected duplicate: " if m.group(1)
                                  else "Duplicate: ", c["detail"])
                    reasons.append({"kind": kind, "cites": c["cites"], "text": text})
                kinds.append(kind)

        # next steps: retrieve the matching exception procedure and use its 'Action:' sentence
        steps, seen = [], set()
        for kind in dict.fromkeys(kinds):
            hit = ctx.retrieve(NAME, ACTION_QUERIES[kind], k=1, doc_type="policy")[0]
            cite = ctx.cite(hit)
            m = re.search(r"Action:\s*(.+)", hit["text"], re.S)
            action = (m.group(1) if m else hit["text"]).strip()
            if action not in seen:
                seen.add(action)
                steps.append({"text": action[0].upper() + action[1:], "cite": cite})
        for r in reasons:
            r["cites"] = [c for c in dict.fromkeys(r.get("cites", [])) if c]

        label = {"ON_HOLD": "on hold", "DUPLICATE": "a duplicate", "NEEDS_REVIEW": "unreadable/incomplete"}[verdict]
        summary = f"Invoice is {label}: {len(reasons)} issue(s) found."
        ctx.step(NAME, summary + " " + (reasons[0]["text"][:160] if reasons else ""),
                 {"reasons": len(reasons), "next_steps": [s["cite"] for s in steps]})
        return {"summary": summary, "reasons": reasons, "next_steps": steps}
