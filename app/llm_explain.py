"""OPTIONAL: a plain-language explanation of an exception, written by an AI model.

Off unless a key is set. The model never decides anything: it only rewrites the reasons and next
steps that the rule-based Exceptions agent already produced, in simple words for an AP clerk, and is
told to add no new facts or numbers. Any error returns None and the app carries on without it.

Which provider (first one found wins):
  GEMINI_API_KEY     -> Google Gemini (free tier at aistudio.google.com)
  LLM_API_KEY        -> any OpenAI-compatible service (Groq, OpenRouter, Ollama...): also set LLM_BASE_URL, LLM_MODEL
  ANTHROPIC_API_KEY  -> Claude (paid)
"""
import os

import requests

PROMPT = ("You help an accounts-payable clerk. Below are the verified findings about one invoice that "
          "cannot be approved yet. Explain in 3-4 short, simple sentences why it is stuck and what to do "
          "next. Use ONLY the facts and numbers given; add nothing new, do not give an approval decision.\n\n")


def _provider():
    e = os.environ.get
    if e("GEMINI_API_KEY"):
        return "openai", "https://generativelanguage.googleapis.com/v1beta/openai", e("GEMINI_API_KEY"), \
            e("AP_EXPLAIN_MODEL", "gemini-3.5-flash-lite")
    if e("LLM_API_KEY") and e("LLM_BASE_URL") and e("LLM_MODEL"):
        return "openai", e("LLM_BASE_URL").rstrip("/"), e("LLM_API_KEY"), e("LLM_MODEL")
    if e("ANTHROPIC_API_KEY"):
        return "anthropic", "https://api.anthropic.com", e("ANTHROPIC_API_KEY"), \
            e("AP_EXPLAIN_MODEL", "claude-sonnet-5-5")
    return None


def available() -> bool:
    return _provider() is not None


def explain(exc: dict) -> str | None:
    prov = _provider()
    if not prov or not exc:
        return None
    kind, base, key, model = prov
    facts = "\n".join(["Findings:"] + [f"- {r['text']}" for r in exc.get("reasons", [])]
                      + ["Next steps:"] + [f"- {s['text']}" for s in exc.get("next_steps", [])])
    msg = [{"role": "user", "content": PROMPT + facts}]
    try:
        if kind == "openai":
            r = requests.post(base + "/chat/completions", headers={"Authorization": f"Bearer {key}"},
                              json={"model": model, "max_tokens": 400, "messages": msg}, timeout=30)
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"]
        else:
            r = requests.post(base + "/v1/messages",
                              headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                              json={"model": model, "max_tokens": 300, "messages": msg}, timeout=30)
            r.raise_for_status()
            text = "".join(b.get("text", "") for b in r.json().get("content", []))
        return (text or "").strip() or None
    except Exception:
        return None