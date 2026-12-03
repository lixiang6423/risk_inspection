"""语义向量化与混合聚类：支持本地 ONNX 模型、OpenAI 兼容接口和 TF-IDF 兜底。"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform

from .config import ConfigError, SemanticConfig

_ONNX_MODEL_LOCK = threading.Lock()
_ONNX_MODEL_CACHE: dict[str, Any] = {}
_CARRIER_TOKEN_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "中国移动",
        "移动专网",
        "移动物联网",
        "移动卡",
        "移动通信",
        "移动无线",
        "移动专线",
        "移动宽带",
        "移动团购",
        "移动套餐",
    ),
    (
        "中国电信",
        "电信专网",
        "电信物联网",
        "电信卡",
        "电信通信",
        "电信无线",
        "电信专线",
        "电信宽带",
        "电信套餐",
    ),
    (
        "中国联通",
        "联通专网",
        "联通物联网",
        "联通卡",
        "联通通信",
        "联通无线",
        "联通专线",
        "联通宽带",
        "联通套餐",
    ),
)


def _carrier_groups(text: str) -> set[int]:
    return {
        idx
        for idx, tokens in enumerate(_CARRIER_TOKEN_GROUPS)
        if any(token in text for token in tokens)
    }


def _normalize_rows(matrix: np.ndarray) -> np.ndarray:
    if matrix.size == 0:
        return matrix.astype(np.float32)
    arr = np.asarray(matrix, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    return arr / norms


class SqliteVectorCache:
    """持久化向量缓存，避免重复推理或重复调用接口。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS embedding_cache (
                model TEXT NOT NULL,
                text_hash TEXT NOT NULL,
                text TEXT NOT NULL,
                dim INTEGER NOT NULL,
                vector BLOB NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (model, text_hash)
            )
            """
        )
        return connection

    @staticmethod
    def _hash_text(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def get_many(self, model: str, texts: list[str]) -> dict[str, np.ndarray]:
        if not texts:
            return {}
        hash_to_text = {self._hash_text(text): text for text in texts}
        hashes = list(hash_to_text.keys())
        found: dict[str, np.ndarray] = {}
        with self._connect() as connection:
            for start in range(0, len(hashes), 400):
                chunk = hashes[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = connection.execute(
                    f"""
                    SELECT text_hash, dim, vector
                    FROM embedding_cache
                    WHERE model = ? AND text_hash IN ({placeholders})
                    """,
                    [model, *chunk],
                ).fetchall()
                for text_hash, dim, blob in rows:
                    vec = np.frombuffer(blob, dtype=np.float32).copy()
                    if vec.shape[0] == dim:
                        found[hash_to_text[text_hash]] = vec
        return found

    def put_many(self, model: str, items: dict[str, np.ndarray]) -> None:
        if not items:
            return
        now = datetime.now().isoformat(sep=" ", timespec="seconds")
        rows = []
        for text, vec in items.items():
            arr = np.asarray(vec, dtype=np.float32).ravel()
            rows.append(
                (model, self._hash_text(text), text, int(arr.shape[0]), arr.tobytes(), now)
            )
        with self._connect() as connection:
            connection.executemany(
                """
                INSERT OR REPLACE INTO embedding_cache (
                    model, text_hash, text, dim, vector, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            connection.commit()


class EmbeddingProvider(Protocol):
    def embed(self, texts: list[str]) -> np.ndarray:
        ...


class TfidfEmbeddingProvider:
    """基于字符 n-gram TF-IDF 的轻量离线向量化器（零模型文件依赖）。"""

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        from sklearn.feature_extraction.text import TfidfVectorizer

        try:
            vectorizer = TfidfVectorizer(
                analyzer="char_wb",
                ngram_range=(2, 4),
                sublinear_tf=True,
                lowercase=True,
            )
            matrix = vectorizer.fit_transform(texts).toarray()
        except ValueError:
            vectorizer = TfidfVectorizer(analyzer="char", lowercase=True)
            matrix = vectorizer.fit_transform(texts).toarray()
        return _normalize_rows(matrix)


class LocalOnnxEmbeddingProvider:
    """基于 fastembed / ONNX Runtime 的本地离线中文向量模型。"""

    def __init__(
        self,
        model_name: str = "BAAI/bge-small-zh-v1.5",
        cache_path: str | Path | None = "output/embedding_cache.db",
        batch_size: int = 64,
    ) -> None:
        self.model_name = model_name
        self.batch_size = max(1, batch_size)
        self.cache = SqliteVectorCache(cache_path) if cache_path else None

    @classmethod
    def _get_model(cls, model_name: str) -> Any:
        with _ONNX_MODEL_LOCK:
            model = _ONNX_MODEL_CACHE.get(model_name)
            if model is None:
                try:
                    from fastembed import TextEmbedding
                except ImportError as exc:  # pragma: no cover
                    raise ConfigError(
                        "local_onnx 向量后端需要安装 fastembed（pip install fastembed）"
                    ) from exc
                model = TextEmbedding(model_name=model_name)
                _ONNX_MODEL_CACHE[model_name] = model
            return model

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        unique_texts = list(dict.fromkeys(texts))
        cached = (
            self.cache.get_many(self.model_name, unique_texts)
            if self.cache is not None
            else {}
        )
        missing = [text for text in unique_texts if text not in cached]
        if missing:
            model = self._get_model(self.model_name)
            vectors = list(model.embed(missing, batch_size=self.batch_size))
            new_items = {
                text: _normalize_rows(np.asarray([vec], dtype=np.float32))[0]
                for text, vec in zip(missing, vectors)
            }
            if self.cache is not None:
                self.cache.put_many(self.model_name, new_items)
            cached.update(new_items)
        ordered = np.vstack([cached[text] for text in texts])
        return _normalize_rows(ordered)


class OpenAIEmbeddingProvider:
    """调用 OpenAI 兼容 /v1/embeddings 接口（内网/云端服务），并带本地缓存。"""

    def __init__(
        self,
        api_base: str,
        model: str,
        api_key_env: str = "EMBEDDING_API_KEY",
        timeout_seconds: float = 30.0,
        batch_size: int = 64,
        cache_path: str | Path | None = "output/embedding_cache.db",
        http_client: Any = None,
    ) -> None:
        if not api_base:
            raise ConfigError("openai_api 向量后端必须配置 semantic.api_base")
        if not model:
            raise ConfigError("openai_api 向量后端必须配置 semantic.model")
        self.api_base = api_base.rstrip("/")
        self.model = model
        self.api_key_env = api_key_env
        self.timeout_seconds = timeout_seconds
        self.batch_size = max(1, batch_size)
        self.cache = SqliteVectorCache(cache_path) if cache_path else None
        self._http_client = http_client

    def _request_batch(self, batch: list[str]) -> list[np.ndarray]:
        import httpx

        api_key = os.environ.get(self.api_key_env, "").strip() if self.api_key_env else ""
        if self.api_key_env and not api_key and self._http_client is None:
            raise ConfigError(f"环境变量 {self.api_key_env} 未设置，无法调用 Embedding API")

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        url = (
            self.api_base
            if self.api_base.endswith("/embeddings")
            else f"{self.api_base}/embeddings"
        )
        payload = {"model": self.model, "input": batch}

        if self._http_client is not None:
            response = self._http_client.post(url, json=payload, headers=headers)
        else:  # pragma: no cover - 外部网络路径
            with httpx.Client(timeout=self.timeout_seconds) as client:
                response = client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        data = response.json()["data"]
        data = sorted(data, key=lambda item: int(item.get("index", 0)))
        return [np.asarray(item["embedding"], dtype=np.float32) for item in data]

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        unique_texts = list(dict.fromkeys(texts))
        cache_key_model = f"openai:{self.api_base}:{self.model}"
        cached = (
            self.cache.get_many(cache_key_model, unique_texts)
            if self.cache is not None
            else {}
        )
        missing = [text for text in unique_texts if text not in cached]
        for start in range(0, len(missing), self.batch_size):
            batch = missing[start : start + self.batch_size]
            vectors = self._request_batch(batch)
            new_items = {
                text: _normalize_rows(np.asarray([vec], dtype=np.float32))[0]
                for text, vec in zip(batch, vectors)
            }
            if self.cache is not None:
                self.cache.put_many(cache_key_model, new_items)
            cached.update(new_items)
        ordered = np.vstack([cached[text] for text in texts])
        return _normalize_rows(ordered)


class SemanticMatcher:
    """混合语义匹配器：标准标的原型匹配 + 组内平均连接层次聚类。"""

    def __init__(
        self,
        config: SemanticConfig,
        provider: EmbeddingProvider | None = None,
    ) -> None:
        self.config = config
        self.enabled = config.provider != "disabled"
        self._provider = provider

    def _get_provider(self) -> EmbeddingProvider:
        if self._provider is not None:
            return self._provider
        if self.config.provider == "local_onnx":
            self._provider = LocalOnnxEmbeddingProvider(
                model_name=self.config.model,
                cache_path=self.config.cache_path or None,
                batch_size=self.config.batch_size,
            )
        elif self.config.provider == "openai_api":
            self._provider = OpenAIEmbeddingProvider(
                api_base=self.config.api_base,
                model=self.config.model,
                api_key_env=self.config.api_key_env,
                timeout_seconds=self.config.timeout_seconds,
                batch_size=self.config.batch_size,
                cache_path=self.config.cache_path or None,
            )
        elif self.config.provider == "tfidf":
            self._provider = TfidfEmbeddingProvider()
        else:
            raise ConfigError(f"不支持的向量后端：{self.config.provider}")
        return self._provider

    def match_prototypes(
        self, texts: list[str], category: str
    ) -> dict[str, tuple[str, float]]:
        """将去重后的短语与对应类别的标准标的原型库做余弦相似度匹配。"""

        if not self.enabled or not texts:
            return {}
        proto_map = self.config.prototypes.get(category, {})
        if not proto_map:
            return {}

        unique_texts = list(dict.fromkeys(text for text in texts if text))
        if not unique_texts:
            return {}

        proto_labels: list[str] = []
        proto_phrases: list[str] = []
        for canonical_label, phrases in proto_map.items():
            for phrase in phrases or [canonical_label]:
                if phrase:
                    proto_labels.append(canonical_label)
                    proto_phrases.append(phrase)
        if not proto_phrases:
            return {}

        threshold = (
            self.config.prototype_threshold_goods
            if category == "货物"
            else self.config.prototype_threshold_service
        )

        provider = self._get_provider()
        vectors = provider.embed([*unique_texts, *proto_phrases])
        text_vecs = vectors[: len(unique_texts)]
        proto_vecs = vectors[len(unique_texts) :]
        sim_matrix = text_vecs @ proto_vecs.T

        matches: dict[str, tuple[str, float]] = {}
        for row_idx, text in enumerate(unique_texts):
            scores = sim_matrix[row_idx]
            best_idx = int(np.argmax(scores))
            best_score = float(scores[best_idx])
            if best_score >= threshold:
                matches[text] = (proto_labels[best_idx], round(best_score, 4))
        return matches

    @staticmethod
    def min_similarity_for_subset(
        subset_texts: list[str],
        text_to_uid: dict[str, int],
        raw_sim_matrix: np.ndarray,
    ) -> float:
        """根据预计算的原始余弦相似度矩阵，返回子集文本的最小两两相似度。"""

        uids = list(
            dict.fromkeys(text_to_uid[text] for text in subset_texts if text in text_to_uid)
        )
        if len(uids) <= 1:
            return 1.0
        sub = raw_sim_matrix[np.ix_(uids, uids)]
        mask = ~np.eye(len(uids), dtype=bool)
        return round(float(np.min(sub[mask])), 4)

    def cluster_texts(
        self,
        texts: list[str],
        threshold: float,
        linkage_method: str = "average",
        boost_terms: list[str] | None = None,
        boost_delta: float = 0.0,
        boost_min_sim: float = 0.60,
        guard_entities: bool = True,
    ) -> tuple[list[list[int]], list[float]]:
        """对一组文本按唯一短语去重后做层次聚类，返回下标簇及簇内最低原始相似度。"""

        clusters, min_sims, _, _ = self.cluster_texts_with_matrix(
            texts,
            threshold=threshold,
            linkage_method=linkage_method,
            boost_terms=boost_terms,
            boost_delta=boost_delta,
            boost_min_sim=boost_min_sim,
            guard_entities=guard_entities,
        )
        return clusters, min_sims

    def cluster_texts_with_matrix(
        self,
        texts: list[str],
        threshold: float,
        linkage_method: str = "average",
        boost_terms: list[str] | None = None,
        boost_delta: float = 0.0,
        boost_min_sim: float = 0.60,
        guard_entities: bool = True,
    ) -> tuple[list[list[int]], list[float], dict[str, int], np.ndarray]:
        """对一组文本按唯一短语去重后做层次聚类，同时返回映射与原始相似度矩阵。"""

        if not texts:
            return [], [], {}, np.zeros((0, 0), dtype=np.float32)

        unique_texts = list(dict.fromkeys(texts))
        text_to_uid = {text: idx for idx, text in enumerate(unique_texts)}
        if len(unique_texts) <= 1:
            return (
                [list(range(len(texts)))],
                [1.0],
                text_to_uid,
                np.ones((len(unique_texts), len(unique_texts)), dtype=np.float32),
            )

        provider = self._get_provider()
        vecs = provider.embed(unique_texts)
        raw_sim_matrix = np.clip(vecs @ vecs.T, -1.0, 1.0)
        np.fill_diagonal(raw_sim_matrix, 1.0)
        sim_matrix = raw_sim_matrix.copy()

        if boost_terms and boost_delta > 0:
            term_sets = [
                {term for term in boost_terms if term and term in text}
                for text in unique_texts
            ]
            size = len(unique_texts)
            for i in range(size):
                if not term_sets[i]:
                    continue
                for j in range(i + 1, size):
                    if (
                        sim_matrix[i, j] >= boost_min_sim
                        and (term_sets[i] & term_sets[j])
                    ):
                        boosted = min(1.0, float(sim_matrix[i, j]) + boost_delta)
                        sim_matrix[i, j] = boosted
                        sim_matrix[j, i] = boosted

        if guard_entities:
            carrier_sets = [_carrier_groups(text) for text in unique_texts]
            size = len(unique_texts)
            for i in range(size):
                if not carrier_sets[i]:
                    continue
                for j in range(i + 1, size):
                    if carrier_sets[j] and not (carrier_sets[i] & carrier_sets[j]):
                        sim_matrix[i, j] = 0.0
                        sim_matrix[j, i] = 0.0

        np.fill_diagonal(sim_matrix, 1.0)

        dist_matrix = np.clip(1.0 - sim_matrix, 0.0, 2.0)
        np.fill_diagonal(dist_matrix, 0.0)
        condensed = squareform(dist_matrix, checks=False)
        tree = linkage(condensed, method=linkage_method)
        labels = fcluster(tree, t=max(0.0, 1.0 - threshold), criterion="distance")

        uid_clusters: dict[int, list[int]] = {}
        for uid, cluster_id in enumerate(labels):
            uid_clusters.setdefault(int(cluster_id), []).append(uid)

        index_clusters: dict[int, list[int]] = {}
        for record_idx, text in enumerate(texts):
            cluster_id = int(labels[text_to_uid[text]])
            index_clusters.setdefault(cluster_id, []).append(record_idx)

        ordered_ids = sorted(index_clusters.keys())
        result_clusters: list[list[int]] = []
        min_similarities: list[float] = []
        for cid in ordered_ids:
            result_clusters.append(index_clusters[cid])
            uids = uid_clusters[cid]
            if len(uids) <= 1:
                min_similarities.append(1.0)
            else:
                sub = raw_sim_matrix[np.ix_(uids, uids)]
                mask = ~np.eye(len(uids), dtype=bool)
                min_sim = float(np.min(sub[mask]))
                min_similarities.append(round(min_sim, 4))
        return result_clusters, min_similarities, text_to_uid, raw_sim_matrix
