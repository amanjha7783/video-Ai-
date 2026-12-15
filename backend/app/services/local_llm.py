"""Lazy CPU inference for the optional local Qwen model. No separate daemon."""

import atexit
from functools import lru_cache
from importlib.util import find_spec
import json
import logging
from pathlib import Path
from threading import Lock

from fastapi import HTTPException

from app.core.config import settings

log = logging.getLogger(__name__)
_inference_lock = Lock()
ROOT = Path(__file__).resolve().parents[2]


def model_path() -> Path:
    return ROOT / settings.llm_local_model


def available() -> bool:
    return bool(settings.llm_local_model and model_path().is_file() and find_spec("llama_cpp"))


@lru_cache(maxsize=1)
def load_model():
    from llama_cpp import Llama

    model = Llama(
        model_path=str(model_path()),
        n_ctx=8192,
        n_threads=settings.llm_threads,
        n_threads_batch=settings.llm_threads,
        n_batch=384,
        n_gpu_layers=0,
        use_mmap=True,
        verbose=False,
    )
    atexit.register(model.close)
    return model


def output_grammar(schema, roman):
    from llama_cpp import LlamaGrammar
    from llama_cpp.llama_grammar import json_schema_to_gbnf

    # Small models can switch back to the input script despite the language prompt.
    # Constrain generated prose only. Source OCR and the original transcript are untouched.
    excluded = r"\u0900-\u097f\u0980-\u0dff\u3040-\u30ff\u4e00-\u9fff" if roman else ""
    if schema:
        rules = json_schema_to_gbnf(json.dumps(schema))
        rules = rules.replace("char ::= [^", r"char ::= [^\x00-\x1f" + excluded)
        return LlamaGrammar.from_string(rules, verbose=False)
    if roman:
        return LlamaGrammar.from_string("root ::= [^" + excluded + "]+", verbose=False)
    return None


def complete(
    system: str, user: str, temperature: float, schema: dict | None = None, *, roman: bool = False
) -> str:
    # llama.cpp's context is stateful. Serialize access to the single mmap'd model.
    with _inference_lock:
        try:
            model = load_model()
            clean = user.replace("<|", "< |")
            prompt = (
                f"<|im_start|>system\n{system}<|im_end|>\n"
                f"<|im_start|>user\n{clean}<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n\n</think>\n\n"
            )
            tokens = model.tokenize(prompt.encode(), add_bos=False, special=True)
            room = model.n_ctx() - len(tokens) - 1
            if room < 256:
                raise HTTPException(422, "This section is too long for the local model. Try a shorter selection.")
            grammar = output_grammar(schema, roman)
            maximum = 900 if schema and schema.get("type") == "object" else 2304
            response = model.create_completion(
                tokens,
                max_tokens=min(maximum, room),
                temperature=temperature,
                repeat_penalty=1.05,
                grammar=grammar,
                stop=["<|im_end|>", "<|endoftext|>"],
                seed=42,
            )
            choice = response["choices"][0]
            text = choice["text"].strip()
            if choice["finish_reason"] == "length" or not text:
                raise HTTPException(502, "Local generation was incomplete. Retry with a smaller request.")
            return text
        except HTTPException:
            raise
        except Exception as exc:
            log.error("local_generation_failed %s", type(exc).__name__)
            raise HTTPException(
                503, "Local model unavailable. Run the local model setup and restart the backend."
            ) from exc
