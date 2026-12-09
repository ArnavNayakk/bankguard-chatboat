"""Sentence embeddings for semantic retrieval.

Model: sentence-transformers/all-MiniLM-L6-v2 (384-d), pinned to a hub revision.
Default backend `onnx`: the model's official ONNX export executed with onnxruntime + HF tokenizers,
then mean pooling over the attention mask and L2 normalisation -- the same Transformer -> Pooling(mean)
-> Normalize pipeline sentence-transformers runs for this model. Chosen because the dev host's
Smart App Control blocks PyTorch DLLs (docs/DESIGN_DECISIONS.md). The optional
`sentence_transformers` backend runs the identical model on PyTorch (used for the parity check).

No fake embeddings: if the model cannot be loaded, EmbeddingUnavailable is raised and retrieval
degrades to BM25-only, which is reported in readiness and every trace."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import numpy as np


class EmbeddingUnavailable(RuntimeError):
    pass


class Embedder(Protocol):
    model_id: str
    backend: str
    dim: int

    def encode(self, texts: list[str]) -> np.ndarray: ...


def l2_normalize(mat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Row-normalise; rows with zero norm stay zero (cosine 0) and are reported via the mask."""
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    zero = (norms[:, 0] == 0)
    safe = np.where(norms == 0, 1.0, norms)
    return (mat / safe).astype(np.float32), zero


@dataclass
class OnnxMiniLMEmbedder:
    model_name: str
    revision: str
    offline: bool = False
    max_length: int = 256
    batch_size: int = 32
    backend: str = "onnx"
    dim: int = 384

    def __post_init__(self) -> None:
        try:
            import onnxruntime as ort
            from huggingface_hub import hf_hub_download
            from tokenizers import Tokenizer
        except Exception as exc:  # noqa: BLE001 -- any import/DLL failure means unavailable
            raise EmbeddingUnavailable(f"onnx backend dependencies unavailable: {exc}") from exc
        try:
            tok_path = hf_hub_download(self.model_name, "tokenizer.json", revision=self.revision,
                                       local_files_only=self.offline)
            onnx_path = hf_hub_download(self.model_name, "onnx/model.onnx", revision=self.revision,
                                        local_files_only=self.offline)
        except Exception as exc:  # noqa: BLE001
            raise EmbeddingUnavailable(f"model files unavailable (offline={self.offline}): {exc}") from exc
        self._tokenizer = Tokenizer.from_file(tok_path)
        self._tokenizer.enable_truncation(self.max_length)
        self._tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")  # noqa: S106 - tokenizer pad token
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self._session = ort.InferenceSession(onnx_path, sess_options=opts, providers=["CPUExecutionProvider"])
        self._inputs = {i.name for i in self._session.get_inputs()}
        self._lock = threading.Lock()  # tokenizer padding state is not thread-safe
        self.model_id = f"{self.model_name}@{self.revision[:8]}"

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        out = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            with self._lock:
                enc = self._tokenizer.encode_batch(batch)
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feeds = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self._inputs:
                feeds["token_type_ids"] = np.zeros_like(ids)
            hidden = self._session.run(None, feeds)[0]  # (batch, seq, 384)
            m = mask[..., None].astype(np.float32)
            pooled = (hidden * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
            out.append(pooled)
        vecs, _ = l2_normalize(np.vstack(out))
        return vecs


@dataclass
class SentenceTransformersEmbedder:
    model_name: str
    revision: str
    offline: bool = False
    backend: str = "sentence_transformers"
    dim: int = 384

    def __post_init__(self) -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except Exception as exc:  # noqa: BLE001 -- includes OSError from blocked DLLs
            raise EmbeddingUnavailable(f"sentence-transformers unavailable: {exc}") from exc
        self._model = SentenceTransformer(self.model_name, revision=self.revision, device="cpu",
                                          local_files_only=self.offline)
        self.model_id = f"{self.model_name}@{self.revision[:8]}"

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        vecs = self._model.encode(texts, normalize_embeddings=True, convert_to_numpy=True)
        return np.asarray(vecs, dtype=np.float32)


@lru_cache(maxsize=4)
def build_embedder(backend: str, model_name: str, revision: str, offline: bool) -> Embedder:
    """Process-wide singleton per configuration (loading the model costs ~0.7 s). Failures are not
    cached, so a later call can succeed once the model becomes available."""
    if backend == "disabled":
        raise EmbeddingUnavailable("embedding backend disabled by configuration")
    if backend == "sentence_transformers":
        return SentenceTransformersEmbedder(model_name, revision, offline)
    return OnnxMiniLMEmbedder(model_name, revision, offline)
