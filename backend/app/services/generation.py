"""Scoped checkpoints keep a long CPU translation or note job resumable."""

import json
from hashlib import sha256

from app.models import GenerationDraft


def signature(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def resume(db, video_id, task, language, digest):
    draft = db.get(GenerationDraft, (video_id, task, language))
    if draft and draft.signature == digest:
        return list(draft.items)
    return []


def checkpoint(db, video_id, task, language, digest, items, total):
    db.merge(GenerationDraft(video_id=video_id, task=task, language=language, signature=digest, items=items))
    db.commit()
    return {"done": False, "completed": len(items), "total": total, "language": language}


def discard(db, video_id, task, language):
    db.query(GenerationDraft).filter_by(video_id=video_id, task=task, language=language).delete()


def study_schema(kind, count, sources):
    if kind not in {"mcqs", "viva", "flashcards", "short-answer"}:
        return None
    props = {"question": {"type": "string"}}
    if kind == "mcqs":
        props["options"] = {"type": "array", "items": {"type": "string"}, "minItems": 4, "maxItems": 4}
    props["answer"] = {"type": "string"}
    if kind in {"mcqs", "short-answer"}:
        props["explanation"] = {"type": "string"}
    if kind in {"mcqs", "viva"}:
        props["difficulty"] = {"enum": ["easy", "medium", "hard"]}
    props["source"] = {"enum": list(range(1, sources + 1))}
    return object_list(props, count)


def object_list(properties, maximum):
    item = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    return {"type": "array", "items": item, "minItems": 1, "maxItems": maximum}
