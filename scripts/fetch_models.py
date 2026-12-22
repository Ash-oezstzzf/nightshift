"""Download the two optional search models into .models/ (about 220 MB, once).

Only the files that are needed, from one pinned revision each; the weights are checked by SHA-256.
Run: `python scripts/fetch_models.py` after `pip install .[search]`.
"""

from __future__ import annotations

from huggingface_hub import snapshot_download

from nightshift.tools.semantic import EMBEDDER, RERANKER, check_weights

FILES = ["model.safetensors", "*.json", "vocab.txt", "1_Pooling/config.json"]


def main() -> int:
    for model in (EMBEDDER, RERANKER):
        print(f"{model.repo} ({model.licence})")
        snapshot_download(
            model.repo,
            revision=model.revision,
            local_dir=model.folder,
            allow_patterns=FILES,
            ignore_patterns=["onnx/*"],
        )
        check_weights(model)
        print(f"  ready in {model.folder}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
