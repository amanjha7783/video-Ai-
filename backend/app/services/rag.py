from collections import Counter
from functools import lru_cache
import logging
import math
import re
import unicodedata
from typing import Any

from app.core.config import settings
from app.models import BoardVector, Chapter, Slide, LectureNote
from sqlalchemy.orm import Session
from app.models import TranscriptChunk, TranscriptSegment, Video
from app.services.embeddings import embed_texts, cosine_similarity


def build_chunks(
    segments: list[dict[str, Any]], max_words: int = 180, overlap_words: int = 35
) -> list[dict[str, Any]]:
    """Create timestamp-aware chunks without splitting the source segment metadata."""
    chunks: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    word_count = 0
    for segment in segments:
        text = (segment.get("text") or "").strip()
        if not text:
            continue
        words = len(text.split())
        gap = bool(current and segment["start"] - current[-1]["end"] > 10)
        if current and (gap or word_count + words > max_words or segment["end"] - current[0]["start"] > 75):
            chunks.append(_pack_chunk(current, len(chunks)))
            # Carry recent segments into the next chunk for contextual overlap.
            overlap: list[dict[str, Any]] = []
            overlap_count = 0
            for old in reversed(current if not gap else []):
                old_words = len(old["text"].split())
                if overlap_count + old_words > overlap_words or segment["end"] - old["start"] > 75:
                    break
                overlap.insert(0, old)
                overlap_count += old_words
            current = overlap
            word_count = overlap_count
        current.append({**segment, "text": text})
        word_count += words
    if current:
        chunks.append(_pack_chunk(current, len(chunks)))
    return chunks


def _pack_chunk(segments: list[dict[str, Any]], index: int) -> dict[str, Any]:
    return {
        "chunk_index": index,
        "text": " ".join(item["text"] for item in segments),
        "start": float(segments[0].get("start", 0)),
        "end": float(segments[-1].get("end", 0)),
    }


def index_video(db: Session, video: Video, segments: list[dict[str, Any]]) -> int:
    db.query(TranscriptChunk).filter(TranscriptChunk.video_id == video.id).delete()
    chunks = build_chunks(segments)
    vectors = embed_texts([chunk["text"] for chunk in chunks])
    for chunk, vector in zip(chunks, vectors):
        db.add(
            TranscriptChunk(
                video_id=video.id,
                chunk_index=chunk["chunk_index"],
                text=chunk["text"],
                start=chunk["start"],
                end=chunk["end"],
                language=video.language,
                embedding=vector,
            )
        )
    db.flush()
    return len(chunks)


def transcript_segments(db: Session, video_id: str) -> list[dict[str, Any]]:
    rows = (
        db.query(TranscriptSegment)
        .filter(TranscriptSegment.video_id == video_id)
        .order_by(TranscriptSegment.segment_index)
        .all()
    )
    return [{"text": row.text, "start": row.start, "end": row.end, "speaker": row.speaker} for row in rows]


log = logging.getLogger(__name__)
STOP = set(
    "a an the of at on and is this it in what how are was to explain give show me teacher about board video lecture please".split()
)


def tokens(text):
    # Include combining marks in Indic tokens. Add bigrams for unspaced CJK text.
    normalized = unicodedata.normalize("NFKC", text).casefold()
    words = re.findall(r"[\w\u0300-\u036f\u0900-\u0dff]+|[=±∫√≤≥]", normalized)
    extra = [w[i : i + 2] for w in words if re.search(r"[\u3040-\u9fff]", w) for i in range(len(w) - 1)]
    return [w for w in words + extra if w not in STOP]


def bm25(query, texts):
    docs = [Counter(tokens(text)) for text in texts]
    terms = set(tokens(query))
    avg = sum(d.total() for d in docs) / max(1, len(docs)) or 1
    df = Counter(term for d in docs for term in terms.intersection(d))
    idf = {t: math.log(1 + (len(docs) - df[t] + 0.5) / (df[t] + 0.5)) for t in terms}
    return [
        sum(idf[t] * d[t] * 2.5 / (d[t] + 1.5 * (0.25 + 0.75 * d.total() / avg)) for t in terms if t in d)
        for d in docs
    ]


def fuse(rankings):
    scores = Counter()
    for ranking in rankings:
        for rank, idx in enumerate(ranking, 1):
            scores[idx] += 1 / (60 + rank)
    return scores


@lru_cache(maxsize=1)
def reranker(name):
    from sentence_transformers import CrossEncoder

    return CrossEncoder(name)


def followup_query(question, history):
    if re.search(
        r"\b(it|this|that|those|these|easier|another|simpler|more|example|again|why|same|them)\b|इसे|इसका|आसान|उदाहरण",
        question,
        re.I,
    ):
        previous = [m.content for m in history if m.role == "user"][:2]
        return " ".join([question] + [q[:350] for q in previous])
    return question


def evidence(db, video_id):
    rows = db.query(TranscriptChunk).filter_by(video_id=video_id).order_by(TranscriptChunk.chunk_index).all()
    items = [
        dict(chunk_id=r.id, text=r.text, start=r.start, end=r.end, source="speech", vector=r.embedding)
        for r in rows
    ]
    if not rows:
        items = [
            dict(**c, source="speech", chunk_id=None, vector=None)
            for c in build_chunks(transcript_segments(db, video_id))
        ]
    boards = db.query(Slide).filter_by(video_id=video_id, included=True).order_by(Slide.timestamp_seconds).all()
    vectors = dict(
        db.query(BoardVector.slide_id, BoardVector.embedding)
        .join(Slide, Slide.id == BoardVector.slide_id)
        .filter(Slide.video_id == video_id, Slide.included.is_(True))
        .all()
    )
    for b in boards:
        if b.ocr_text:
            items.append(
                dict(
                    chunk_id=None,
                    source="board",
                    text=b.ocr_text,
                    start=b.timestamp_seconds,
                    end=b.timestamp_seconds,
                    slide_id=b.id,
                    vector=vectors.get(b.id),
                )
            )
    # Derived notes are search hints. Never use model prose as primary evidence.
    notes = db.query(LectureNote).filter_by(video_id=video_id).all()
    for note in notes:
        for sec in note.content["sections"]:
            if sec["mode"] != "model":
                continue
            for item in items:
                if item["end"] >= sec["start"] and item["start"] <= sec["end"]:
                    item["hints"] = item.get("hints", "") + f" {sec['title']} {sec['takeaway']}"
    return items, boards


def retrieve(db: Session, video_id: str, query: str, top_k: int = 5, *, overview=False) -> list[dict[str, Any]]:
    items, boards = evidence(db, video_id)
    timestamp = re.search(r"(?<!\d)(?:(\d+):)?(\d+):([0-5]\d)(?!\d)", query)
    target = None
    if timestamp:
        h, m, s = timestamp.groups()
        target = int(h or 0) * 3600 + int(m) * 60 + int(s)
        # A point query should cite the original segment, even inside a long chunk.
        exact = [s for s in transcript_segments(db, video_id) if s["start"] <= target <= s["end"]]
        if exact:
            items = [dict(**s, source="speech", chunk_id=None, vector=None) for s in exact]
        else:
            items = [item for item in items if item["source"] == "board" and abs(item["start"] - target) <= 2]
    chapter = re.search(r"after chapter\s+(\d+)", query, re.I)
    if chapter:
        chapters = db.query(Chapter).filter_by(video_id=video_id).order_by(Chapter.start).all()
        n = int(chapter[1])
        if not 1 <= n <= len(chapters):
            return []
        items = [item for item in items if item["end"] > chapters[n - 1].end]
        overview = True
    wants_board = bool(re.search(r"board|slide|बोर्ड", query, re.I))
    if wants_board and not chapter and not any(b.ocr_text for b in boards):
        # The image itself can be shown even when no text was legible.
        frames = [b for b in boards if target is None or abs(b.timestamp_seconds - target) <= 2]
        if frames and (not items or re.search(r"show|display|दिखा", query, re.I)):
            return [
                dict(
                    chunk_id=None,
                    source="image",
                    text="Board image · no readable OCR",
                    start=b.timestamp_seconds,
                    end=b.timestamp_seconds,
                    seek=b.timestamp_seconds,
                    slide_id=b.id,
                    board_time=b.timestamp_seconds,
                    context=[],
                    score=0.0,
                )
                for b in frames[:top_k]
            ]
    if not items:
        return []
    overview = overview or bool(
        re.search(r"summari[sz]e|summary|main ideas|takeaways|exam|mcqs?|पूरे|सारांश", query, re.I)
    )
    texts = [(x["text"] + x.get("hints", ""))[:4000] for x in items]
    lexical = bm25(query, texts)

    def rank(scores, minimum=0):
        return sorted((i for i, score in enumerate(scores) if score > minimum), key=lambda i: -scores[i])

    rankings = [rank(lexical)]
    if target is not None:
        rankings = [list(range(len(items)))]
    elif any(x["vector"] is not None for x in items) or (
        boards and not any(x["source"] == "speech" for x in items)
    ):
        try:
            missing = [i for i, x in enumerate(items) if x["vector"] is None]
            qv, *extra = embed_texts([query] + [texts[i] for i in missing])
            for i, vec in zip(missing, extra):
                items[i]["vector"] = vec
            scores = [float(cosine_similarity(qv, x["vector"])) for x in items]
            rankings.append(rank(scores, settings.min_semantic_score))
        except Exception:
            log.warning("semantic_search_unavailable")
    if re.search(r"formula|equation|सूत्र|समीकरण", query, re.I):
        rankings.append([i for i, x in enumerate(items) if re.search("[=∫√±≈∑]", x["text"])])
    if wants_board:
        rankings.append([i for i, x in enumerate(items) if x["source"] == "board"])
    scores = fuse(rankings)
    ordered = [i for i, _ in scores.most_common()]
    if settings.reranker_model and ordered and target is None:
        try:
            pool = ordered[:30]
            predicted = reranker(settings.reranker_model).predict([(query, texts[i]) for i in pool])
            ordered = [i for _, i in sorted(zip(predicted, pool), reverse=True)]
        except Exception:
            log.warning("reranking_unavailable")
    if overview and target is None:
        chronology = sorted(range(len(items)), key=lambda i: items[i]["start"])
        k = min(top_k, len(items))
        ordered = [
            max(chronology[i * len(items) // k : (i + 1) * len(items) // k], key=lambda j: scores[j])
            for i in range(k)
        ]
    segments = transcript_segments(db, video_id)
    results = []
    for idx in ordered[:top_k]:
        x = {k: v for k, v in items[idx].items() if k not in {"vector", "hints"}}
        start, end = x["start"], x["end"]
        x.update(score=scores[idx], seek=target if target is not None else start)
        related = [
            b
            for b in boards
            if (b.section_start if b.section_start is not None else b.timestamp_seconds) <= end
            and b.timestamp_seconds >= start - 10
        ]
        if related and "slide_id" not in x:
            x["slide_id"] = min(related, key=lambda b: abs(b.timestamp_seconds - start)).id
        if "slide_id" in x:
            x["board_time"] = next(b.timestamp_seconds for b in boards if b.id == x["slide_id"])
        x["context"] = [
            dict(start=t["start"], end=t["end"], text=t["text"])
            for t in segments
            if (
                start - 8 <= t["end"] <= start
                or end <= t["start"] <= end + 8
                or (x["source"] == "board" and t["start"] <= start <= t["end"])
            )
        ][:4]
        results.append(x)
    return results
