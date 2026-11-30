from __future__ import annotations

_model = None
_model_name = None


def embed_text(text: str, database=None) -> list[float] | None:
    global _model, _model_name
    from iptv_pilot.settings import load_embedding

    cfg = load_embedding(database)
    backend = str(cfg["backend"]).strip().lower()
    if backend in {"", "none", "disabled"}:
        return None
    if backend != "sentence_transformers":
        raise RuntimeError(f"unsupported EMBEDDING_BACKEND={backend}")
    if not text.strip():
        raise ValueError("cannot embed empty text")

    from sentence_transformers import SentenceTransformer

    model_name = cfg["model"]
    if _model is None or _model_name != model_name:
        _model = SentenceTransformer(model_name)
        _model_name = model_name
    vector = _model.encode(text, normalize_embeddings=True).astype(float).tolist()
    dimensions = int(cfg["dimensions"])
    if len(vector) != dimensions:
        raise RuntimeError(f"embedding dimensions mismatch: expected={dimensions} actual={len(vector)}")
    return vector
