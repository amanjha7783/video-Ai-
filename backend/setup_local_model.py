"""Install a checksum-verified, CPU-friendly local model in ignored storage."""

import hashlib
from pathlib import Path
import sys

from huggingface_hub import hf_hub_download

REPO = "unsloth/Qwen3.5-2B-GGUF"
REVISION = "f6d5376be1edb4d416d56da11e5397a961aca8ae"
NAME = "Qwen3.5-2B-Q4_K_M.gguf"
SHA256 = "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"


def install():
    import llama_cpp

    folder = Path(__file__).resolve().parents[1] / "storage" / "models"
    print(f"Preparing {NAME} for llama.cpp Python {llama_cpp.__version__}", flush=True)
    path = Path(hf_hub_download(repo_id=REPO, revision=REVISION, filename=NAME, local_dir=folder))
    with path.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != SHA256:
            sys.exit("Local model integrity check failed. Check the file before enabling it.")
    # Verify that the installed CPU runtime can actually read these weights.
    model = llama_cpp.Llama(model_path=str(path), n_ctx=512, n_gpu_layers=0, verbose=False)
    try:
        if not model.tokenize(b"VideoMind"):
            sys.exit("The local runtime could not read the model vocabulary.")
    finally:
        model.close()
    print(f"Verified {path.name}. The API can use it on the next start.")


if __name__ == "__main__":
    install()
