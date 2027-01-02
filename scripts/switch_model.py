#!/usr/bin/env python3
"""Update Basic Memory multilingual embedding model & similarity threshold on the host.

Runs outside the read-only Memory Hub web container. Updates Basic Memory's config.json
for one of the curated multilingual FastEmbed models and prints the exact container
restart & reindex steps.

Example:
    python3 scripts/switch_model.py \
      --bm-config /path/to/basic-memory/config.json \
      --model intfloat/multilingual-e5-large \
      --min-similarity 0.72
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hub.store import EMBEDDING_MODELS

MODELS_BY_NAME = {m["model"]: m for m in EMBEDDING_MODELS}
MODELS_BY_ID = {m["id"]: m for m in EMBEDDING_MODELS}


def resolve_model(spec: str) -> dict:
    if spec in MODELS_BY_NAME:
        return MODELS_BY_NAME[spec]
    if spec in MODELS_BY_ID:
        return MODELS_BY_ID[spec]
    valid = ", ".join(m["model"] for m in EMBEDDING_MODELS)
    raise SystemExit(f"Unsupported model: {spec}\nSupported: {valid}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Configure Basic Memory multilingual embedding model and min_similarity."
    )
    parser.add_argument(
        "--model",
        required=True,
        help="Model name or short ID (minilm-l12 | mpnet-base | multilingual-e5-large)",
    )
    parser.add_argument(
        "--min-similarity",
        type=float,
        default=None,
        help="Override semantic_min_similarity (0.05-0.95); defaults to model recommendation",
    )
    parser.add_argument(
        "--bm-config",
        default=None,
        help="Path to Basic Memory config.json to update in place (optional; dry-run if omitted)",
    )
    args = parser.parse_args(argv)

    info = resolve_model(args.model)
    min_sim = (
        round(max(0.05, min(args.min_similarity, 0.95)), 2)
        if args.min_similarity is not None
        else info["recommended_min_similarity"]
    )

    patch = {
        "semantic_embedding_provider": "fastembed",
        "semantic_embedding_model": info["model"],
        "semantic_embedding_dimensions": info["dimensions"],
        "semantic_min_similarity": min_sim,
    }

    if args.bm_config:
        cfg_path = Path(args.bm_config)
        data = (
            json.loads(cfg_path.read_text(encoding="utf-8"))
            if cfg_path.exists()
            else {}
        )
        data.update(patch)
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"Updated {cfg_path} -> {info['model']} ({info['dimensions']}d, min_similarity={min_sim})")
    else:
        print(json.dumps(patch, ensure_ascii=False, indent=2))

    print(
        f"Hardware note: estimated RAM {info['ram_hint']}, disk ~{info['disk_mb']} MB. "
        "Restart Basic Memory and rebuild vector embeddings after changing dimensions."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
