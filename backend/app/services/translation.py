"""Produce one translation per caption. Only the server supplies times and speaker IDs."""

import json
import re

from fastapi import HTTPException

from app.services.languages import output_language
from app.services.llm import generate


def caption_batch(segments, offset, *, limit=16):
    # Bound by both count and size. Split long captions individually at inference time.
    batch = []
    size = 0
    for segment in segments[offset : offset + limit]:
        if batch and size + len(segment["text"]) > 1400:
            break
        batch.append(segment)
        size += len(segment["text"])
    return batch


def local_translation(texts, language):
    if len(texts) == 1 and len(texts[0]) > 1400:
        chunks = [texts[0][n : n + 1200] for n in range(0, len(texts[0]), 1200)]
        return [" ".join(local_translation([chunk], language)[0] for chunk in chunks)]
    count = len(texts)
    style = output_language(language)
    system = (
        f"Translate the captions into {style}. "
        "Translate faithfully, preserving speaker perspective (my vs your) and tense. If English words were transcribed phonetically in Hindi, "
        "restore their English spelling. Keep formulas, names and numbers. Do not answer the speaker. "
        "Return a JSON array of translated strings in input order, one string per caption. "
        "Do not join or skip captions."
    )
    schema = {"type": "array", "items": {"type": "string"}, "minItems": count, "maxItems": count}
    source = texts
    if language == "hinglish":
        # Indexed fields keep near-identical greetings and short fragments aligned.
        source = {f"c{i}": text for i, text in enumerate(texts)}
        schema = {
            "type": "object",
            "properties": {k: {"type": "string"} for k in source},
            "required": list(source),
            "additionalProperties": False,
        }
        system = (
            "Har subtitle ko Hinglish mein badlo. Hindi ko English letters mein likho aur English words ki sahi spelling rakho. "
            "English sentences ko conversational Hindi mein translate karo, Roman script mein. "
            "Sirf translation likho, sawaal ka jawab ya extra explanation mat do. Keep numbers and formulas unchanged. "
            "Return a JSON object with the same keys, one short string per input line. Never merge lines or repeat other captions."
        )
    try:
        result = generate(system, json.dumps(source, ensure_ascii=False), 0, schema=schema, language=language)
        values = json.loads(result)
        if isinstance(source, dict):
            if not isinstance(values, dict) or values.keys() != source.keys():
                raise ValueError
            values = [values[k] for k in source]
        if not isinstance(values, list) or len(values) != count:
            raise ValueError
        if len(set(texts)) >= 4 and len({str(t) for t in values}) * 2 < len(set(texts)):
            raise ValueError("The model repeated different captions")
    except (ValueError, HTTPException) as exc:
        if isinstance(exc, HTTPException) and exc.status_code == 503:
            raise
        if count == 1:
            raise HTTPException(
                502, "A caption could not be translated. Retry to resume from the last saved batch."
            ) from exc
        mid = count // 2
        return local_translation(texts[:mid], language) + local_translation(texts[mid:], language)
    for i, text in enumerate(values):
        if not isinstance(text, str) or not text.strip():
            if count == 1:
                raise HTTPException(502, "The model returned an empty caption. Retry to resume.")
            values[i] = local_translation([texts[i]], language)[0]
    return values


def translate_study_items(items):
    # With JSON keys in English the model occasionally writes entire questions
    # in English. Translate just the prose, leaving answer indices and times alone.
    fields = []
    for item in items:
        for target, key in [(item, "question"), (item, "answer"), (item, "explanation")] + [
            (item["options"], i) for i in range(len(item.get("options", [])))
        ]:
            if isinstance(target, dict) and key not in target:
                continue
            text = target[key]
            if (
                isinstance(text, str)
                and len(text.split()) >= 3
                and not re.search(
                    r"\b(hai|hain|tha|thi|hota|hoti|ka|ki|ke|ko|kya|kyun|kaise|mein|aur|agar|toh|se|karo|liye|hoga|hogi)\b",
                    text,
                    re.IGNORECASE,
                )
                and len(re.findall("[a-zA-Z]{2,}", text)) >= 2
            ):
                fields.append((target, key, text))
    for start in range(0, len(fields), 4):
        batch = fields[start : start + 4]
        translated = local_translation([text for _, _, text in batch], "hinglish")
        for (target, key, text), value in zip(batch, translated, strict=True):
            if sorted(re.findall(r"\d+(?:\.\d+)?", text)) == sorted(re.findall(r"\d+(?:\.\d+)?", value)):
                target[key] = value
