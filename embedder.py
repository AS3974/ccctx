"""Single source of truth for embeddings.

Every vector in the database must come from here, with the right prefix.
Mixing models or forgetting a prefix corrupts search silently.
"""

from functools import lru_cache

MODEL_NAME = "nomic-ai/nomic-embed-text-v1.5"
DIMENSIONS = 768

# nomic requires task prefixes; quality drops noticeably without them
DOC_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(MODEL_NAME, trust_remote_code=True)


def symbol_text(name, kind, path, code) -> str:
    """What we actually embed: context header plus the code itself."""
    header = f"{kind} {name or '(anonymous)'} in {path}"
    return f"{header}\n{code}"


def embed_documents(texts: list[str], batch_size: int = 32) -> list[list[float]]:
    vectors = _model().encode(
        [DOC_PREFIX + t for t in texts],
        batch_size=batch_size,
        show_progress_bar=True,
        normalize_embeddings=True,
    )
    return [v.tolist() for v in vectors]


def embed_query(text: str) -> list[float]:
    v = _model().encode(QUERY_PREFIX + text, normalize_embeddings=True)
    return v.tolist()
