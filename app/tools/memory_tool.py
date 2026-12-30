"""Long-term memory tools backed by SQLite storage."""

from __future__ import annotations

from typing import Any

from app.storage import Storage


async def memory_save(
    storage: Storage,
    content: str,
    category: str = "general",
) -> dict[str, Any]:
    clean = (content or "").strip()
    if not clean:
        return {"error": "Informe o conteúdo da memória a salvar."}
    record = storage.save_memory(content=clean, category=category or "general")
    return {"saved": True, "memory": record}


async def memory_search(
    storage: Storage,
    query: str = "",
) -> dict[str, Any]:
    items = storage.search_memories(query=query or "", limit=20)
    return {"count": len(items), "memories": items}
