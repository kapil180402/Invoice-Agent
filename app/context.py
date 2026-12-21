"""CaseContext: what every agent gets. All side effects (ERP tool calls, retrieval, logging)
go through here, so *nothing* an agent does can skip the audit log or the role checks."""
from app import audit
from app.mcp_client import ToolRefused, get_client
from app.rag.kb import KnowledgeBase

_kb = None


def get_kb() -> KnowledgeBase:
    global _kb
    if _kb is None:
        _kb = KnowledgeBase()
    return _kb


class CaseContext:
    def __init__(self, case_id: str, role: str, actor: str):
        self.case_id, self.role, self.actor = case_id, role, actor
        self.erp = get_client()
        self.kb = get_kb()
        self.steps: list[dict] = []         # human-readable trace shown on the page
        self.citations: dict[str, dict] = {}

    # -- logging ---------------------------------------------------------------------------
    def log(self, kind, agent, action, detail=None):
        audit.write(self.case_id, self.role, self.actor, kind, agent, action, detail)

    def step(self, agent: str, summary: str, detail=None):
        """An agent finished a step: shown in the trace AND written to the audit log."""
        self.steps.append({"agent": agent, "summary": audit.masker.text(summary)})
        self.log("agent", agent, summary, detail)

    # -- ERP tools (MCP) -------------------------------------------------------------------
    def tool(self, agent: str, name: str, **args):
        args = {"role": self.role, **args}
        shown = {k: ("<redacted>" if k == "approval_token" else v) for k, v in args.items()}
        self.log("tool_call", agent, f"MCP call {name}", {"tool": name, "args": shown})
        try:
            result = self.erp.call(name, args)
        except ToolRefused as e:
            self.log("denied", agent, f"MCP tool {name} refused", {"tool": name, "error": str(e)})
            raise
        audit.masker.learn(result)          # remember any personal data so it is masked everywhere
        self.log("tool_call", agent, f"MCP result {name}", {"tool": name, "result": _summarise(result)})
        return result

    # -- RAG ---------------------------------------------------------------------------------
    def retrieve(self, agent: str, query: str, k: int = 3, doc_type: str = "", supplier_id: str = ""):
        hits = self.kb.search(query, k=k, doc_type=doc_type, supplier_id=supplier_id)
        self.log("retrieval", agent, f"Retrieved {len(hits)} passage(s)",
                 {"query": query, "filter": {"doc_type": doc_type, "supplier_id": supplier_id},
                  "hits": [{"cite": h["cite"], "score": h["score"]} for h in hits]})
        return hits

    def cite(self, hit: dict, quote: str = "") -> str:
        """Register a retrieved passage as a citation and return its id (e.g. 'AP-POL-001 §3.2')."""
        key = hit["cite"]
        text = quote or hit["text"]
        if key not in self.citations:
            self.citations[key] = {"cite": key, "title": hit["title"], "quotes": []}
        if text not in self.citations[key]["quotes"]:
            self.citations[key]["quotes"].append(text)
        return key


def _summarise(result: dict, max_items: int = 6) -> dict:
    """Keep the audit log readable: long lists are cut down to a few items + a count."""
    out = {}
    for k, v in result.items():
        if isinstance(v, list) and len(v) > max_items:
            out[k] = v[:max_items] + [f"... (+{len(v) - max_items} more)"]
        else:
            out[k] = v
    return out
