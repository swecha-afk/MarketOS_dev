"""Hybrid lexical + vector retrieval over customer feedback, with rank fusion and reranking.

The vectors are sparse TF-IDF over words, character n-grams and product concepts, computed in
process. They are *not* neural embeddings. This keeps retrieval deterministic, free of external
calls, and workspace-scoped by construction, because the index only ever contains rows from an
already-authorized query. A vector database is not justified at the current corpus bound.
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Sequence

MAX_CORPUS = 5000
CHUNK_WORDS = 60
CHUNK_OVERLAP = 15
RRF_K = 60

STOP = frozenset(
    "a an and are as at be been but by can could did do does for from had has have how i if in into is it its just "
    "me my no not of on or our so than that the their them then there these they this to too up us was we were what "
    "when where which who why will with would you your about after all also am any because".split()
)
CONCEPTS = {
    "payment": "payment pay paid card charge charged billing visa mastercard transaction bank upi wallet declined",
    "failure": "fail failed fails failing error broken bug crash crashes crashed declined reject rejected stuck wrong",
    "freeze": "freeze freezes froze frozen hang hangs hung stuck unresponsive spinner spinning loading loads",
    "slow": "slow sluggish lag laggy wait waiting forever delay delayed takes seconds",
    "address": "address postcode zip pincode street city shipping delivery autocomplete autofill",
    "checkout": "checkout cart basket order purchase buy buying place",
    "search": "search searching find finding results filter filters ranking relevant query look looking",
    "onboarding": "onboarding signup register registration account welcome tutorial setup create",
    "abandon": "abandon abandoned gave quit leave left stopped uninstall uninstalled elsewhere competitor",
    "positive": "love great excellent easy fast helpful amazing perfect smooth good",
    "price": "price prices pricing cost expensive cheap discount coupon fee fees",
    "android": "android pixel samsung galaxy oneplus xiaomi phone",
}


def _stem(word: str) -> str:
    for suffix in ("ingly", "ing", "edly", "ed", "ies", "es", "ly", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


_CONCEPT_BY_STEM: dict[str, set[str]] = defaultdict(set)
for _concept, _terms in CONCEPTS.items():
    for _term in _terms.split():
        _CONCEPT_BY_STEM[_stem(_term)].add(_concept)


def tokens(text: str) -> list[str]:
    return [_stem(word) for word in re.findall(r"[a-z0-9]+", text.lower()) if word not in STOP]


def embedding_features(text: str) -> Counter:
    words = tokens(text)
    features: Counter = Counter()
    for word in words:
        features[f"w:{word}"] += 1.0
        for concept in _CONCEPT_BY_STEM.get(word, ()):
            features[f"c:{concept}"] += 1.5
        padded = f"#{word}#"
        for index in range(len(padded) - 2):
            features[f"g:{padded[index:index + 3]}"] += 0.25
    return features


def chunk_text(text: str, size: int = CHUNK_WORDS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    words = text.split()
    if len(words) <= size:
        return [text.strip()]
    step = size - overlap
    return [" ".join(words[start:start + size]) for start in range(0, max(1, len(words) - overlap), step)]


@dataclass
class SearchDocument:
    id: str
    text: str
    submitted_at: datetime
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class SearchHit:
    document: SearchDocument
    passage: str
    score: float
    lexical_rank: int | None
    vector_rank: int | None


class HybridIndex:
    def __init__(self, documents: Sequence[SearchDocument]) -> None:
        self.documents = list(documents)[:MAX_CORPUS]
        self.chunks: list[tuple[int, str]] = [
            (index, chunk) for index, document in enumerate(self.documents) for chunk in chunk_text(document.text)
        ]
        self._words = [Counter(tokens(chunk)) for _, chunk in self.chunks]
        self._lengths = [sum(counts.values()) for counts in self._words]
        self._average = (sum(self._lengths) / len(self._lengths)) if self._lengths else 1.0
        self._postings: dict[str, list[int]] = defaultdict(list)
        for position, counts in enumerate(self._words):
            for word in counts:
                self._postings[word].append(position)
        raw = [embedding_features(chunk) for _, chunk in self.chunks]
        frequency: Counter = Counter()
        for features in raw:
            frequency.update(features.keys())
        total = len(raw)
        self._idf = {name: math.log((1 + total) / (1 + count)) + 1 for name, count in frequency.items()}
        self._vectors: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for position, features in enumerate(raw):
            weighted = {name: value * self._idf[name] for name, value in features.items()}
            norm = math.sqrt(sum(value * value for value in weighted.values())) or 1.0
            for name, value in weighted.items():
                self._vectors[name].append((position, value / norm))

    def _lexical(self, query: str) -> dict[int, float]:
        scores: dict[int, float] = defaultdict(float)
        total = len(self.chunks)
        for word in set(tokens(query)):
            matches = self._postings.get(word, ())
            if not matches:
                continue
            idf = math.log(1 + (total - len(matches) + 0.5) / (len(matches) + 0.5))
            for position in matches:
                count = self._words[position][word]
                scores[position] += idf * count * 2.2 / (
                    count + 1.2 * (0.25 + 0.75 * self._lengths[position] / self._average)
                )
        return scores

    def _vector(self, query: str) -> dict[int, float]:
        features = {
            name: value * self._idf[name]
            for name, value in embedding_features(query).items() if name in self._idf
        }
        norm = math.sqrt(sum(value * value for value in features.values()))
        scores: dict[int, float] = defaultdict(float)
        if norm:
            for name, value in features.items():
                for position, weight in self._vectors[name]:
                    scores[position] += weight * value / norm
        return scores

    def search(self, query: str, *, limit: int = 10, minimum_similarity: float = 0.12) -> list[SearchHit]:
        lexical = self._lexical(query)
        vector = {position: score for position, score in self._vector(query).items() if score >= minimum_similarity}

        def ranks(scores: dict[int, float]) -> dict[int, int]:
            ordered = sorted(scores, key=lambda position: (-scores[position], position))[:200]
            return {position: rank for rank, position in enumerate(ordered, start=1)}

        lexical_ranks, vector_ranks = ranks(lexical), ranks(vector)
        # A lexical hit alone must share meaning too; a single incidental word is not relevance.
        candidates = [position for position in vector_ranks] + [
            position for position in lexical_ranks if position not in vector_ranks and lexical[position] >= 2.0
        ]
        query_concepts = {concept for word in tokens(query) for concept in _CONCEPT_BY_STEM.get(word, ())}
        best: dict[int, tuple[float, int]] = {}
        for position in candidates:
            fused = sum(1 / (RRF_K + rank[position]) for rank in (lexical_ranks, vector_ranks) if position in rank)
            chunk_concepts = {c for word in self._words[position] for c in _CONCEPT_BY_STEM.get(word, ())}
            coverage = len(query_concepts & chunk_concepts) / len(query_concepts) if query_concepts else 0.0
            score = fused * (1 + 0.6 * coverage)
            document_index = self.chunks[position][0]
            if document_index not in best or score > best[document_index][0]:
                best[document_index] = (score, position)
        ordered = sorted(
            best.items(), key=lambda item: (-item[1][0], -self.documents[item[0]].submitted_at.timestamp(), item[0])
        )[:limit]
        top = 2 / (RRF_K + 1) * 1.6
        return [
            SearchHit(
                document=self.documents[index],
                passage=self.chunks[position][1],
                score=round(min(1.0, score / top), 4),
                lexical_rank=lexical_ranks.get(position),
                vector_rank=vector_ranks.get(position),
            )
            for index, (score, position) in ordered
        ]
