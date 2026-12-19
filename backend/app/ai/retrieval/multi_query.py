"""Multi-query: search with the whole text **and** with its focused parts (IIAPP-4).

An investigation searches the knowledge base with one long text: the incident's
title, system, description and its top error templates, one per line
(`retrieval_query`). As one vector, that text is a blur of several topics: a
runbook about just one of the errors can rank low.

So the search also asks with each line that says something on its own (at
least MIN_WORDS content words): the title, the description, each error
template. Qdrant fuses all the result lists (RRF): a passage that matches the
whole incident, or one of its errors very well, comes out on top.

No language model is used: the parts are already there, it's deterministic,
offline and free, and nothing new is sent anywhere. A one-line question (the
knowledge base's Ask box) stays one query.
"""

from app.ai.embeddings.keywords import content_words

MIN_WORDS = 3  # a bare service name ("payment-gateway") says too little


def sub_queries(text: str, max_queries: int) -> list[str]:
    """The whole text first, then its distinct informative lines, at most `max_queries`."""
    queries = [text.strip()]
    for line in text.splitlines():
        line = " ".join(line.split())
        if len(content_words(line)) >= MIN_WORDS and line not in queries:
            queries.append(line)
    return queries[: max(1, max_queries)]
