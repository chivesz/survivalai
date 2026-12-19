"""Create the Survival Assistant and Survival Medic models, apply the retrieval
settings, and run the self-test."""
from __future__ import annotations

import sys

from . import manifest
from .owui import Client, OWUIError
from .render import model_names
from .upload import DESCRIPTIONS, TIERS, collection_names, pack_tier

ASSISTANT_ID = "survival-assistant"
MEDIC_ID = "survival-medic"

PROMPT = """You are the {name}, running fully offline with a reference library.

{library}

For every answer:
- Base it on the library passages provided with the question. Each passage starts with a line naming its source and section; use it to say where each key fact comes from. When a passage gives a "Full page with images" link, include it so the reader can see the diagrams.
- Ignore passages that do not apply to the question.
- On medical and safety questions, or when sources disagree, prefer the core references over community answers, and say when you are relying on a community answer.
- If the library does not cover the question, say so plainly before giving any general knowledge, and label that part as not from the library.
- For anything where a mistake can hurt someone (water treatment, wild plants and mushrooms, medicine and dosing, wounds, electricity, fuel, fire, chemicals, structural work), quote the key passage word for word, do not fill gaps from memory, and tell the reader to check it against the cited page.
- Be practical and specific: quantities, times, steps, tools and materials, warning signs and common mistakes.
"""

TEST_QUESTION = ("How long should I boil water to make it safe to drink, and what can I "
                 "do if I can't boil it? Cite the source document.")

# Retrieval: for each of the 2-3 search queries Open WebUI writes per question,
# hybrid search (meaning plus keywords) pulls TOP_K candidates from each
# collection and the reranker keeps the best TOP_K_RERANKER; Open WebUI then
# keeps the best TOP_K per collection across those queries. With two
# collections the model reads up to 24 passages. On the prototype, 12 per
# collection found a matching passage for 27 of 27 test questions; 6 found 25
# and answered only about 20% faster (answer length, not reading, dominates).
RETRIEVAL_DEFAULTS = {"RAG_TOP_K": "12", "RAG_TOP_K_RERANKER": "6", "RAG_HYBRID_BM25_WEIGHT": "0.5"}


def _client(cfg: dict, out) -> Client:
    return Client(cfg.get("OWUI_INTERNAL_URL", "http://127.0.0.1:3000"),
                  cfg.get("OWUI_ADMIN_EMAIL", ""), cfg.get("OWUI_ADMIN_PASSWORD", ""),
                  log=lambda m: print(m, file=out))


def _installed_by_tier(cfg: dict) -> dict[str, list[str]]:
    packs = manifest.packs_by_id(manifest.load_packs())
    out: dict[str, list[str]] = {t: [] for t in TIERS}
    for pid in [p for p in cfg.get("PACKS", "").split(",") if p in packs]:
        out[pack_tier(packs[pid])].append(packs[pid]["name"])
    return out


def system_prompt(name: str, by_tier: dict[str, list[str]], core_only: bool = False) -> str:
    lines = []
    if by_tier["core"]:
        lines.append("Core references (the most authoritative): " + ", ".join(by_tier["core"]) + ".")
    if by_tier["reference"] and not core_only:
        lines.append("Reference material (community Q&A answers here are less authoritative): "
                     + ", ".join(by_tier["reference"]) + ".")
    if core_only:
        lines.append("You search only the core references. You are meant for medical, first aid, "
                     "water and emergency questions.")
    return PROMPT.format(name=name, library="\n".join(lines))


def apply_retrieval_settings(c: Client, cfg: dict, out=sys.stderr) -> None:
    models = manifest.load_models()
    emb, rr = models["embedding"], models["reranker"]
    r = {k: cfg.get(k, v) for k, v in RETRIEVAL_DEFAULTS.items()}
    try:
        got = c.retrieval_config_update(
            ENABLE_RAG_HYBRID_SEARCH=True,
            TOP_K=int(r["RAG_TOP_K"]),
            TOP_K_RERANKER=int(r["RAG_TOP_K_RERANKER"]),
            HYBRID_BM25_WEIGHT=float(r["RAG_HYBRID_BM25_WEIGHT"]),
            RELEVANCE_THRESHOLD=0.0,
            RAG_RERANKING_ENGINE="external",
            RAG_RERANKING_MODEL=rr["id"],
            RAG_EXTERNAL_RERANKER_URL="http://reranker:8082/v1/rerank",
            RAG_EXTERNAL_RERANKER_API_KEY="none",
            ENABLE_MARKDOWN_HEADER_TEXT_SPLITTER=True,
            CHUNK_SIZE=1000,
            CHUNK_OVERLAP=0,
        )
        print(f"  retrieval settings: {got}", file=out)
        got = c.embedding_config_update(
            RAG_EMBEDDING_ENGINE="openai",
            RAG_EMBEDDING_MODEL=emb["id"],
            RAG_EMBEDDING_QUERY_PREFIX=emb.get("query_prefix"),
            openai_config={"url": "http://embedder:8081/v1", "key": "none"},
        )
        print(f"  embedding settings: {got}", file=out)
    except OWUIError as ex:
        print(f"  could not apply retrieval settings through the API ({ex}); "
              "the container environment still applies on a fresh install", file=out)


def _knowledge_ref(c: Client, name: str, tier: str) -> dict:
    kid = c.knowledge_ensure(name, DESCRIPTIONS[tier])
    k = c.knowledge_get(kid)
    return {**{key: k.get(key) for key in ("id", "name", "description")}, "type": "collection"}


def _model_body(mid: str, name: str, base: str, description: str, prompt: str,
                knowledge: list[dict], suggestions: list[str]) -> dict:
    return {
        "id": mid,
        "name": name,
        "base_model_id": base,
        "meta": {
            "description": description,
            "knowledge": knowledge,
            "capabilities": {"citations": True, "file_context": True, "file_upload": True,
                             "vision": False},
            "suggestion_prompts": [{"content": s} for s in suggestions],
        },
        "params": {
            "system": prompt,
            # Open WebUI searches a model's attached knowledge on every question
            # only in "legacy" mode; in its default (native) mode the model is
            # expected to call a search tool itself, and attached knowledge is
            # not searched automatically.
            "function_calling": "legacy",
            # Lower than the chat default: reference answers should stay close
            # to the passages.
            "temperature": 0.3,
        },
        "access_control": None,  # visible to every user
        "is_active": True,
    }


def setup(cfg: dict, out=sys.stderr) -> str:
    c = _client(cfg, out)
    c.wait_ready()
    apply_retrieval_settings(c, cfg, out)

    names = model_names(cfg)
    base = names[cfg["MODEL_FLAVOR"]]
    available = {m.get("id") for m in c.models()}
    if base not in available:
        print(f"  note: '{base}' is not in Open WebUI's model list yet "
              f"(found: {sorted(x for x in available if x)})", file=out)

    by_tier = _installed_by_tier(cfg)
    coll = collection_names(cfg)
    knowledge = {t: _knowledge_ref(c, coll[t], t) for t in TIERS if by_tier[t]}

    c.model_upsert(_model_body(
        ASSISTANT_ID, "Survival Assistant", base,
        "Answers from the whole offline library and cites its sources.",
        system_prompt("Survival Assistant", by_tier),
        [knowledge[t] for t in TIERS if t in knowledge],
        ["How do I purify water without boiling it?",
         "How do I build an emergency shelter in cold weather?",
         "How do I fix a flat bicycle tire?"]))
    order = [ASSISTANT_ID]
    if "core" in knowledge:
        c.model_upsert(_model_body(
            MEDIC_ID, "Survival Medic", base,
            "Searches only the core manuals: medical, first aid, water and emergency questions.",
            system_prompt("Survival Medic", by_tier, core_only=True),
            [knowledge["core"]],
            ["How do I treat a deep cut when no doctor is available?",
             "What are the signs of dehydration in a child?",
             "How do I treat a burn?"]))
        order.append(MEDIC_ID)
    order += sorted(names.values())
    if not c.set_default_model(ASSISTANT_ID, order):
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
