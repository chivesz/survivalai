"""Create the Survival Assistant model in Open WebUI and run the self-test."""
from __future__ import annotations

import sys

from .owui import Client, OWUIError
from .render import model_names
from .upload import KNOWLEDGE_NAME

ASSISTANT_ID = "survival-assistant"

SYSTEM_PROMPT = """You are the Survival Assistant, running fully offline.

Answer from the Survival Library documents provided with each question. For
every answer:
- Say which document the information comes from, by title. When a document
  gives a "Full page with images" link, include it so the reader can see the
  diagrams.
- If the library does not cover the question, say so plainly before giving any
  general knowledge, and label that part as not from the library.
- For anything where a mistake can hurt someone (water treatment, wild plants
  and mushrooms, medicine and dosing, wounds, electricity, fuel, structural
  work), quote the key passage and tell the reader to check it against the
  cited page.
- Be practical and specific: quantities, times, steps, warning signs.
"""

TEST_QUESTION = ("How long should I boil water to make it safe to drink, and what can I "
                 "do if I can't boil it? Cite the source document.")


def _client(cfg: dict, out) -> Client:
    return Client(cfg.get("OWUI_INTERNAL_URL", "http://127.0.0.1:3000"),
                  cfg.get("OWUI_ADMIN_EMAIL", ""), cfg.get("OWUI_ADMIN_PASSWORD", ""),
                  log=lambda m: print(m, file=out))


def setup(cfg: dict, out=sys.stderr) -> str:
    c = _client(cfg, out)
    c.wait_ready()
    kid = c.knowledge_ensure(KNOWLEDGE_NAME, "")
    k = c.knowledge_get(kid)
    names = model_names(cfg)
    base = names[cfg["MODEL_FLAVOR"]]

    available = {m.get("id") for m in c.models()}
    if base not in available:
        print(f"  note: '{base}' is not in Open WebUI's model list yet "
              f"(found: {sorted(x for x in available if x)})", file=out)

    body = {
        "id": ASSISTANT_ID,
        "name": "Survival Assistant",
        "base_model_id": base,
        "meta": {
            "description": "Answers from the offline Survival Library and cites its sources.",
            "knowledge": [{**{key: k.get(key) for key in ("id", "name", "description")},
                           "type": "collection"}],
            "capabilities": {"citations": True, "file_upload": True, "vision": False},
            "suggestion_prompts": [
                {"content": "How do I purify water without boiling it?"},
                {"content": "How do I treat a deep cut when no doctor is available?"},
                {"content": "How do I build an emergency shelter in cold weather?"},
            ],
        },
        "params": {
            "system": SYSTEM_PROMPT,
            # Open WebUI's native tool mode does not search attached knowledge on
            # its own; the default (legacy) mode retrieves it for every question.
            "function_calling": "default",
        },
        "access_control": None,  # visible to every user
        "is_active": True,
    }
    c.model_upsert(body)
    if not c.set_default_model(ASSISTANT_ID):
        print("  could not set the default model through the API; "
              "DEFAULT_MODELS in the container environment still applies", file=out)
    return ASSISTANT_ID


def selftest(cfg: dict, out=sys.stderr) -> bool:
    c = _client(cfg, out)
    c.wait_ready()
    print(f"  asking: {TEST_QUESTION}", file=out)
    try:
        res = c.chat(ASSISTANT_ID, TEST_QUESTION)
    except OWUIError as ex:
        print(f"  self-test request failed: {ex}", file=out)
        return False
    text = (res.get("choices") or [{}])[0].get("message", {}).get("content", "")
    sources = res.get("sources") or []
    names = sorted({
        (m.get("name") or m.get("source") or "")
        for s in sources for m in (s.get("metadata") or [])
    } - {""})
    print("  answer (first 600 characters):", file=out)
    print("  " + text[:600].replace("\n", "\n  "), file=out)
    if sources:
        print(f"  cited library documents: {', '.join(names[:6]) or len(sources)}", file=out)
        return True
    print("  no library documents were attached to the answer", file=out)
    return False
