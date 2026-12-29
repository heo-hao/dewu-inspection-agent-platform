"""Hybrid RAG 的本地可复现检索：BM25（词法） + 向量哈希（语义近似）分数融合。

生产环境可替换为 Milvus + Elasticsearch 双路召回；此处保留接口与融合公式，
保证离线可测、可复现，且不依赖外部服务。
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from inspection_agent.domain.models import Citation

TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u4e00-\u9fff]")


def tokenize(text: str) -> list[str]:
    """英文按词、中文按字切分（零依赖，适合中英混排的鉴别知识库）。"""

    return TOKEN_RE.findall(text.lower())


@dataclass(frozen=True)
class Doc:
    doc_id: str
    title: str
    text: str
    source_uri: str = ""


class KnowledgeBase:
    """内存检索索引：BM25 词法 + 字符 n-gram 哈希相似度，双路 RRF 融合。"""

    def __init__(self, docs: list[Doc] | None = None) -> None:
        self._docs: list[Doc] = list(docs or [])
        self._tokens: list[list[str]] = [tokenize(f"{d.title} {d.text}") for d in self._docs]
        self._df: Counter[str] = Counter()
        for toks in self._tokens:
            self._df.update(set(toks))
        self._avgdl = sum(len(t) for t in self._tokens) / len(self._tokens) if self._tokens else 1.0

    @classmethod
    def from_directory(cls, directory: Path) -> KnowledgeBase:
        docs: list[Doc] = []
        if directory.exists():
            for path in sorted(directory.glob("*.md")):
                text = path.read_text(encoding="utf-8")
                title = text.splitlines()[0].lstrip("# ").strip() if text else path.stem
                docs.append(
                    Doc(
                        doc_id=path.stem,
                        title=title,
                        text=text,
                        source_uri=str(path.name),
                    )
                )
        return cls(docs)

    def __len__(self) -> int:
        return len(self._docs)

    def _bm25(self, query: list[str], idx: int, k1: float = 1.5, b: float = 0.75) -> float:
        toks = self._tokens[idx]
        tf = Counter(toks)
        n = len(self._docs)
        score = 0.0
        for q in query:
            if q not in tf:
                continue
            idf = math.log(1 + (n - self._df[q] + 0.5) / (self._df[q] + 0.5))
            dl = len(toks)
            score += idf * tf[q] * (k1 + 1) / (tf[q] + k1 * (1 - b + b * dl / self._avgdl))
        return score

    @staticmethod
    def _hash_embed(text: str, dim: int = 128) -> list[float]:
        vec = [0.0] * dim
        toks = tokenize(text)
        grams = toks + [a + b for a, b in pairwise(toks)]
        for g in grams:
            h = int(hashlib.blake2b(g.encode(), digest_size=8).hexdigest(), 16)
            vec[h % dim] += 1.0 if (h >> 8) % 2 == 0 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    @staticmethod
    def _cosine(a: list[float], b: list[float]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=False))

    def search(self, query: str, top_k: int = 4) -> list[Citation]:
        if not self._docs:
            return []
        q_tokens = tokenize(query)
        q_vec = self._hash_embed(query)
        lexical = [self._bm25(q_tokens, i) for i in range(len(self._docs))]
        semantic = [
            self._cosine(q_vec, self._hash_embed(f"{d.title} {d.text}")) for d in self._docs
        ]
        lex_rank = _ranks(lexical)
        sem_rank = _ranks(semantic)
        fused = []
        for i, doc in enumerate(self._docs):
            rrf = 1.0 / (60 + lex_rank[i]) + 1.0 / (60 + sem_rank[i])
            fused.append((rrf, i, doc))
        fused.sort(key=lambda x: (-x[0], x[1]))
        out: list[Citation] = []
        for _rrf, i, doc in fused[:top_k]:
            norm_score = min(
                1.0, max(0.0, (lexical[i] / (lexical[i] + 1.0)) * 0.6 + semantic[i] * 0.4)
            )
            snippet = doc.text.strip().replace("\n", " ")[:180]
            out.append(
                Citation(
                    doc_id=doc.doc_id,
                    title=doc.title,
                    snippet=snippet,
                    score=round(norm_score, 4),
                    source_uri=doc.source_uri,
                    kind="knowledge",
                )
            )
        return out


def _ranks(scores: list[float]) -> list[int]:
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    ranks = [0] * len(scores)
    for rank, idx in enumerate(order, start=1):
        ranks[idx] = rank
    return ranks
