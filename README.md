# AP Invoice Agent (Level 3 capstone)

An AI-style **Accounts Payable assistant**. You upload a supplier invoice (digital PDF, scanned PDF
or a photo). A small team of agents reads it, matches it to the purchase order and goods receipt,
applies the AP policy, and tells you whether it is **ready for approval**, **on hold** (and why),
or a **duplicate**. Nothing is written to the "ERP" until a **Manager** clicks *Approve*.

Everything is a mock: the ERP, suppliers and invoices are synthetic. Out of scope (as specified):
making payments and tax filing.

![screenshot](docs/screenshot-case.png)

---

## 1. Run it (5 minutes)

**You need** Python 3.11+, plus two small programs that read scanned pages:

| OS | Install |
|---|---|
| macOS | `brew install tesseract poppler` |
| Ubuntu/Debian | `sudo apt install tesseract-ocr poppler-utils` |
| Windows | install [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) and [Poppler](https://github.com/oschwartz10612/poppler-windows/releases), and add both `bin` folders to your PATH |

```bash
cd ap-invoice-agent
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py
```
Open **http://127.0.0.1:5000**. (`python run.py --reset` wipes all cases and ERP changes.)

**Run the tests:** `python -m pytest -v` (18 tests, ~7 seconds).

## 2. Try it - a 3-minute walkthrough

1. Pick **Role = Analyst**. In *try a sample* choose `01_clean_digital_match.pdf` and press **Run**.
   → **Ready for approval**, with the policy rules cited (AP-POL-001 §3.1–§3.5).
2. Press **Approve & write to ERP**. → *Refused*: Analysts cannot approve. Open the **Audit log** tab: the refused attempt is there.
3. Switch **Role = Manager** and approve. → The invoice record appears in the **ERP data** tab.
4. Run `01_clean_digital_match.pdf` again (or `03_duplicate_of_01.pdf`). → **Duplicate**.
5. Run `02_price_5pct_over.pdf`. → **On hold**: quotes the PO line *and* the contract price, with next steps.
6. Run `04_scanned_3page.pdf` (a scan) and `05_photo_invoice.jpg` (a phone photo). → All lines read and checked.
7. Open **Audit log**: every agent step, tool call, retrieval and approval. Names, phones, e-mails and account numbers are masked (e.g. `J*** W***`, `***89`).

| Sample file | What it shows |
|---|---|
| 01_clean_digital_match.pdf | Matches PO + goods receipt → ready for approval |
| 02_price_5pct_over.pdf | One line 5% above PO/contract price → hold |
| 03_duplicate_of_01.pdf | Same invoice number as 01, re-issued file → duplicate |
| 04_scanned_3page.pdf | Image-only 3-page scan, 32 line items → read by OCR, all totals add up |
| 05_photo_invoice.jpg | Phone photo (tilted, uneven light) → flattened + OCR'd; payment-terms warning |
| 06_quantity_over_received.pdf | Billed 100, only 80 received → hold |
| 07_math_error.pdf | Line total printed wrong → caught line by line |
| 08_unknown_po.pdf | PO number not in the ERP → hold |

You can also upload your own PDF/JPG/PNG. It must have the layout "Invoice No / Invoice Date / PO Number /
item table / Subtotal / Tax / Total"; anything the Intake agent cannot read is reported as *Needs review*
(values are never guessed).

---

## 3. How it works

```
 Browser page  ──►  Flask app (run.py)
 role + user id        │
                       ▼
                  SUPERVISOR  ──routes──►  INTAKE agent      reads PDF / scan / photo  (OCR)
                       │                   MATCHING agent    3-way match, tolerances, duplicates, maths
                       │                   EXCEPTIONS agent  explains problems, proposes next steps
                       │
        every action goes through CaseContext, which:
          • calls the ERP over MCP (role is sent on every call)      ┌──────────────────────────┐
          • retrieves + cites policy/contract text (RAG)    ───────► │ ERP MCP server (stdio)   │
          • writes the audit log (with PII masking)                  │ suppliers, POs, receipts,│
                                                                     │ invoices  (SQLite mock)  │
 Human approval (Manager)  ──signed approval token──►  create_invoice └──────────────────────────┘
```

**The five required topics - where to find them**

| Topic | What was built | Code |
|---|---|---|
| **MCP** | A real MCP server (stdio) exposing look-up tools (`get_supplier`, `get_purchase_order`, `get_goods_receipts`, `find_invoices`, …) and write tools (`create_invoice`, `update_invoice_status`). The app talks to it through an MCP client. | `app/mcp_servers/erp_server.py`, `app/mcp_client.py` |
| **RAG** | The AP policy and each supplier contract are split into sections and indexed (TF-IDF). For every check the agent *retrieves* the rule or the contract price and cites it (`AP-POL-001 §3.2`, `CON-SUP-001 §3`). | `app/rag/kb.py`, `app/rag/docs/*.md` |
| **Multi-agent** | Intake → Matching → Exceptions, routed by a Supervisor. Each agent's steps appear on the page ("Agent trace") and in the audit log. | `app/agents/` |
| **Reasoning** | Price within 2% (checked against **PO and contract**), quantity must equal goods received (net of earlier invoices, never above ordered), duplicate detection (same file, same number, or look-alike), line-by-line arithmetic plus subtotal/tax/total. | `app/agents/matching.py` |
| **Multimodal** | Digital PDFs (text layer), scanned PDFs (OCR per page) and photos (find the sheet, flatten perspective, even out lighting, deskew, OCR). Multi-page tables supported. | `app/extraction/` |

**The five enterprise rules**

| Rule | How it is enforced |
|---|---|
| Company systems are mock systems behind MCP | All ERP reads and writes made by agents go through the MCP server. (Only the demo seed/reset code touches `erp.db` directly.) |
| Changes wait for human approval | Agents only *propose* a change. The write tool refuses unless it gets a **signed approval token** minted by the *Approve* button for exactly that case and action. Tested by trying to bypass the web layer. |
| Audit log of every step | `Audit log` tab / `GET /api/audit`: agent steps, MCP calls + results, retrievals, supervisor routing, approvals, refusals. |
| Personal data masked | Masked by field name, by pattern (phones, e-mails, long numbers) and by value (anything seen in a tool result). A test fails if any real name/phone/account reaches the log. |
| Role-based tools | `Analyst`: upload/analyse + read ERP. `Manager`: also approve and write. Enforced in the web layer **and again inside the MCP server** (`app/rbac.py`). |

## 4. Folder map

```
run.py                     start the app
app/web/                   Flask API + the single HTML page
app/service.py             upload / decide operations used by the page and tests
app/agents/                supervisor, intake, matching, exceptions
app/extraction/            PDF/OCR/photo reading + invoice parser (+ optional vision fallback)
app/mcp_servers/erp_server.py   the ERP MCP server (tools + role checks + approval token)
app/mcp_client.py          starts the server and calls its tools
app/erp/                   mock ERP database + synthetic seed data
app/rag/                   knowledge base + the policy and contract documents (edit these!)
app/audit.py               audit log + PII masking
app/rbac.py, security.py   roles/permissions, approval tokens
samples/                   8 sample invoices        scripts/   regenerate samples/contracts
tests/                     18 automated tests (one per acceptance criterion + extras)
```

## 5. Things you can change easily
* **Policy wording / tolerance** - edit `app/rag/docs/AP-POLICY.md` (and `PRICE_TOLERANCE_PCT` in `app/config.py`).
* **Suppliers, POs, receipts** - `app/erp/seed.py`, then `python scripts/generate_docs.py` and `python run.py --reset`.
* **New sample invoices** - `python scripts/generate_samples.py`.
* **Roles** - `app/rbac.py`.

## 6. Honest notes and limits
* The agents are **rule-based** (deterministic), not LLM-driven. That makes every decision reproducible and
  explainable, and it runs fully offline. The RAG interface (`KnowledgeBase.search`) and the extraction step are the
  places to plug in an LLM or embeddings later.
* `app/extraction/llm_fallback.py` can re-read a bad **photo** with a vision model if `ANTHROPIC_API_KEY` is set.
  It is **off by default and was not tested** (it needs internet and a key). Local OCR is what the tests cover.
* OCR is only as good as the image. A blurry scan can misread a digit; the arithmetic check then fails and the
  invoice goes on hold instead of being approved with a wrong number.
* The parser expects a conventional layout (see section 2). Very different invoice designs may need parser tweaks.
* The user id is treated as a user identifier (shown in the audit log), not as personal data. There is no login:
  the role dropdown simulates sign-in, which is what the brief asks for. Do not expose this app to the internet.
* Built and tested with the MCP Python SDK **v2** (2.3.0, `MCPServer`). SDK v1 uses different class and attribute
  names (`FastMCP`, `isError`) and was not tried, so `requirements.txt` pins `mcp>=2`.
