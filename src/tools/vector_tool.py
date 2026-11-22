import logging

from langchain_core.tools import tool

from vectorstore.retriever import search_knowledge_base

logger = logging.getLogger("onboard_agent.tools")


@tool
def query_vector_db(query: str) -> str:
    """
    Search the company knowledge base for unstructured information such as
    mission/values, history and organizational structure such as CEO, culture, policies,
    hiring documents and floor descriptions.

    Args:
        query: The employee's natural language question.
    """
    if not query or not query.strip():
        return "No question was provided to search for."

    try:
        results = search_knowledge_base(query)
    except Exception:
        # Full detail to the logs, a generic line to the model: exception text
        # from the vector client carries hostnames, ports and collection names,
        # and whatever the tool returns lands in the prompt and can be
        # reflected back to the user.
        logger.exception("knowledge base search failed")
        return (
            "Error: the knowledge base search failed. Try rephrasing the question or check with HR."
        )

    if not results:
        return "No relevant information was found in the knowledge base for that question."

    return results
