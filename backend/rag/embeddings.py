"""Decoupled embedding client (OpenAI-compatible, Ollama, local ONNX) with clean lexical fallback."""

import json
import math
import os
from pathlib import Path
from threading import RLock
from urllib.parse import urlsplit

import httpx

_ONNX_LOCK = RLock()
_ONNX_CACHE: dict[tuple[str, str], tuple[object, object, str, set[str]]] = {}


def embedding_settings() -> tuple[str, str | None, str, str | None]:
    provider = os.getenv("EMBEDDING_PROVIDER", "none").strip().lower() or "none"
    key = os.getenv("EMBEDDING_API_KEY") or None
    base = (os.getenv("EMBEDDING_BASE_URL") or "").strip().rstrip("/")
    model = os.getenv("EMBEDDING_MODEL") or None
    return provider, key, base, model


def _valid_endpoint(key: str | None, base: str, model: str | None) -> bool:
    if not base or not model:
        return False
    try:
        parsed = urlsplit(base)
    except ValueError:
        return False
    return bool(
        parsed.hostname
        and parsed.scheme in {"https", "http"}
        and not (parsed.username or parsed.password or parsed.query or parsed.fragment)
        and (key or parsed.hostname in {"localhost", "127.0.0.1", "::1"})
    )


def _resolve_onnx_paths(model: str | None) -> tuple[Path, Path, Path] | None:
    raw_dir = (os.getenv("EMBEDDING_MODEL_DIR") or "").strip()
    if raw_dir:
        model_dir = Path(os.path.expandvars(os.path.expanduser(raw_dir)))
    elif model:
        model_dir = Path.home() / ".banking-agent" / "models" / model
    else:
        return None
    if not model_dir.is_dir():
        return None
    tok_path = model_dir / "tokenizer.json"
    if not tok_path.is_file():
        return None
    for candidate in (model_dir / "model.onnx", model_dir / "onnx" / "model.onnx"):
        if candidate.is_file():
            return model_dir, candidate, tok_path
    return None


def _l2_normalize(vectors: list[list[float]]) -> list[list[float]]:
    out: list[list[float]] = []
    for vec in vectors:
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0.0:
            out.append([x / norm for x in vec])
        else:
            out.append(list(vec))
    return out


def embedding_configured() -> bool:
    provider, key, base, model = embedding_settings()
    if provider in {"", "none", "disabled", "off"}:
        return False
    if provider == "openai":
        return _valid_endpoint(key, base, model)
    if provider == "ollama":
        effective_base = base or "http://127.0.0.1:11434"
        return _valid_endpoint(key or "ollama", effective_base, model)
    if provider == "onnx":
        return _resolve_onnx_paths(model) is not None
    return False


def active_embedding_model() -> str | None:
    if not embedding_configured():
        return None
    provider, _, _, model = embedding_settings()
    if model:
        return model
    if provider == "onnx":
        paths = _resolve_onnx_paths(model)
        if paths is not None:
            return paths[0].name
    return None


def _embed_openai(
    texts: list[str], key: str | None, base: str, model: str, timeout: float
) -> list[list[float]] | None:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        with httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
            trust_env=False,
        ) as client:
            response = client.post(
                f"{base}/embeddings",
                headers=headers,
                json={"model": model, "input": texts},
            )
            if response.status_code != 200 or len(response.content) > 16_000_000:
                return None
            payload = response.json()
    except (httpx.HTTPError, ValueError):
        return None

    items = payload.get("data")
    if not isinstance(items, list) or len(items) != len(texts):
        return None
    ordered = sorted(items, key=lambda item: int(item.get("index", 0)))
    vectors: list[list[float]] = []
    for item in ordered:
        vec = item.get("embedding")
        if not isinstance(vec, list) or not vec:
            return None
        try:
            vectors.append([float(v) for v in vec])
        except (TypeError, ValueError):
            return None
    return _l2_normalize(vectors)


def _embed_ollama(
    texts: list[str], key: str | None, base: str, model: str, timeout: float
) -> list[list[float]] | None:
    effective_base = base or "http://127.0.0.1:11434"
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        with httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
            trust_env=False,
        ) as client:
            response = client.post(
                f"{effective_base}/api/embed",
                headers=headers,
                json={"model": model, "input": texts},
            )
            if response.status_code != 200 or len(response.content) > 16_000_000:
                return None
            payload = response.json()
    except (httpx.HTTPError, ValueError):
        return None

    raw_vecs = payload.get("embeddings")
    if raw_vecs is None and isinstance(payload.get("data"), list):
        items = sorted(payload["data"], key=lambda item: int(item.get("index", 0)))
        raw_vecs = [item.get("embedding") for item in items]
    if not isinstance(raw_vecs, list) or len(raw_vecs) != len(texts):
        return None
    vectors: list[list[float]] = []
    for vec in raw_vecs:
        if not isinstance(vec, list) or not vec:
            return None
        try:
            vectors.append([float(v) for v in vec])
        except (TypeError, ValueError):
            return None
    return _l2_normalize(vectors)


def _detect_pooling_mode(model_dir: Path, model: str | None) -> str:
    pooling_cfg = model_dir / "1_Pooling" / "config.json"
    if pooling_cfg.is_file():
        try:
            cfg = json.loads(pooling_cfg.read_text(encoding="utf-8"))
            if cfg.get("pooling_mode_cls_token"):
                return "cls"
            if cfg.get("pooling_mode_mean_tokens"):
                return "mean"
        except (OSError, ValueError):
            pass
    hint = f"{model or ''} {model_dir.name}".lower()
    if "bge-" in hint or "bge_" in hint:
        return "cls"
    return "mean"


def _load_onnx_bundle(model_dir: Path, onnx_path: Path, tok_path: Path, model: str | None):
    cache_key = (str(onnx_path), str(tok_path))
    with _ONNX_LOCK:
        cached = _ONNX_CACHE.get(cache_key)
        if cached is not None:
            return cached
        import onnxruntime as ort
        from tokenizers import Tokenizer

        sess_options = ort.SessionOptions()
        sess_options.log_severity_level = 3
        session = ort.InferenceSession(
            str(onnx_path),
            sess_options=sess_options,
            providers=["CPUExecutionProvider"],
        )
        tokenizer = Tokenizer.from_file(str(tok_path))
        pad_id = tokenizer.token_to_id("[PAD]")
        if pad_id is None:
            pad_id = 0
        pad_token = tokenizer.id_to_token(pad_id) or "[PAD]"
        tokenizer.enable_truncation(max_length=512)
        tokenizer.enable_padding(pad_id=pad_id, pad_token=pad_token)
        pooling = _detect_pooling_mode(model_dir, model)
        input_names = {inp.name for inp in session.get_inputs()}
        bundle = (session, tokenizer, pooling, input_names)
        _ONNX_CACHE[cache_key] = bundle
        return bundle


def _embed_onnx(texts: list[str], model: str | None) -> list[list[float]] | None:
    paths = _resolve_onnx_paths(model)
    if paths is None:
        return None
    model_dir, onnx_path, tok_path = paths
    try:
        import numpy as np

        session, tokenizer, pooling, input_names = _load_onnx_bundle(
            model_dir, onnx_path, tok_path, model
        )
        encoded = tokenizer.encode_batch(texts)
        input_ids = np.array([enc.ids for enc in encoded], dtype=np.int64)
        attention_mask = np.array([enc.attention_mask for enc in encoded], dtype=np.int64)
        feeds: dict[str, object] = {}
        if "input_ids" in input_names:
            feeds["input_ids"] = input_ids
        if "attention_mask" in input_names:
            feeds["attention_mask"] = attention_mask
        if "token_type_ids" in input_names:
            feeds["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)
        outputs = session.run(None, feeds)
        if not outputs:
            return None
        hidden = np.asarray(outputs[0], dtype=np.float32)
        if hidden.ndim == 2:
            pooled = hidden
        elif hidden.ndim == 3:
            if pooling == "cls":
                pooled = hidden[:, 0, :]
            else:
                mask = np.expand_dims(attention_mask.astype(np.float32), axis=-1)
                denom = np.maximum(mask.sum(axis=1), 1e-9)
                pooled = (hidden * mask).sum(axis=1) / denom
        else:
            return None
        norms = np.linalg.norm(pooled, axis=-1, keepdims=True)
        normalized = pooled / np.maximum(norms, 1e-12)
        return normalized.astype(float).tolist()
    except Exception:
        return None


def embed_texts(texts: list[str], timeout: float = 15.0) -> list[list[float]] | None:
    """Compute L2-normalized embeddings via openai/ollama/onnx, or return None if unavailable."""
    if not texts or not embedding_configured():
        return None
    provider, key, base, model = embedding_settings()
    if provider == "openai" and model is not None:
        return _embed_openai(texts, key, base, model, timeout)
    if provider == "ollama" and model is not None:
        return _embed_ollama(texts, key, base, model, timeout)
    if provider == "onnx":
        return _embed_onnx(texts, model)
    return None
