"""
Thin retrieval layer over the vector store. Keeps tools/vector_tool.py
from having to know how the store was built or configured.
"""

import logging

from vectorstore.creation import get_vector_store

logger = logging.getLogger("onboard_agent.vectorstore")

DEFAULT_K = 8


def search_knowledge_base(query: str, k: int = DEFAULT_K) -> str:
    """Return the top-k matching chunks joined into one block of text.

    Exceptions propagate to the caller (tools/vector_tool.py), which owns the
    logging and the user-facing wording. This used to swallow them and return
    the raw exception string as if it were search results, which put connection
    details into the model's prompt.
    """
    results = get_vector_store().similarity_search(query, k=k)
    if not results:
        return ""
    return "\n\n".join(doc.page_content for doc in results)
