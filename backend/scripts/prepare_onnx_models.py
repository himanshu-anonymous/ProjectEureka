"""Export and INT8-quantize MuRIL, multilingual-e5-base, and STGNN models for CPU ONNX Runtime."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger("prepare_onnx_models")

DEFAULT_SENTIMENT_MODEL_ID = "cardiffnlp/twitter-xlm-roberta-base-sentiment"
DEFAULT_MURIL_MODEL_ID = DEFAULT_SENTIMENT_MODEL_ID
DEFAULT_EMBEDDINGS_MODEL_ID = "intfloat/multilingual-e5-base"


def sha256_file(path: Path) -> str:
    """Return hex SHA-256 digest for an artifact on disk."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_manifest(target_dir: Path, payload: Dict[str, Any]) -> Path:
    """Write manifest.json with file checksums and export provenance."""
    target_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = target_dir / "manifest.json"
    enriched = {
        **payload,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest_path.write_text(json.dumps(enriched, indent=2) + "\n", encoding="utf-8")
    return manifest_path


def _quantize_onnx_int8(fp32_path: Path, int8_path: Path) -> None:
    """Dynamically quantize an FP32 ONNX graph to INT8 weights."""
    from onnxruntime.quantization import QuantType, quantize_dynamic

    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        weight_type=QuantType.QInt8,
    )


def export_muril_onnx(
    target_dir: Path,
    model_id: str = DEFAULT_SENTIMENT_MODEL_ID,
    opset: int = 17,
) -> Path:
    """Export and INT8-quantize the multilingual sentiment classifier to ONNX + tokenizer.json."""
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    out_dir = target_dir / "muril"
    out_dir.mkdir(parents=True, exist_ok=True)
    fp32_path = out_dir / "model.fp32.onnx"
    int8_path = out_dir / "model.onnx"

    logger.info("Loading sequence classifier %s...", model_id)
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    model = AutoModelForSequenceClassification.from_pretrained(model_id)
    model.eval()
    tokenizer.save_pretrained(str(out_dir))

    sample = tokenizer("महाराष्ट्र शासन विकास कार्य", return_tensors="pt", padding=True, truncation=True)
    input_names = ["input_ids", "attention_mask"]
    inputs: tuple[Any, ...] = (sample["input_ids"], sample["attention_mask"])
    dynamic_axes: Dict[str, Dict[int, str]] = {
        "input_ids": {0: "batch", 1: "seq"},
        "attention_mask": {0: "batch", 1: "seq"},
        "logits": {0: "batch"},
    }
    if "token_type_ids" in sample:
        input_names.append("token_type_ids")
        inputs = (*inputs, sample["token_type_ids"])
        dynamic_axes["token_type_ids"] = {0: "batch", 1: "seq"}

    with torch.no_grad():
        torch.onnx.export(
            model,
            inputs,
            str(fp32_path),
            input_names=input_names,
            output_names=["logits"],
            dynamic_axes=dynamic_axes,
            opset_version=opset,
            do_constant_folding=True,
        )

    _quantize_onnx_int8(fp32_path, int8_path)
    for leftover in out_dir.glob("model.fp32.onnx*"):
        leftover.unlink(missing_ok=True)

    id2label = getattr(model.config, "id2label", None) or {
        0: "negative",
        1: "neutral",
        2: "positive",
    }
    pad_token = tokenizer.pad_token or ("[PAD]" if "bert" in model_id.lower() and "roberta" not in model_id.lower() else "<pad>")
    pad_id = int(tokenizer.pad_token_id) if tokenizer.pad_token_id is not None else 0
    model_tag = "xlm-roberta-sentiment-onnx-int8" if "xlm" in model_id.lower() else "muril-onnx-int8"
    return write_manifest(
        out_dir,
        {
            "model": model_tag,
            "model_id": model_id,
            "model_file": int8_path.name,
            "tokenizer_file": "tokenizer.json",
            "quantization": "int8",
            "pad_token": pad_token,
            "pad_id": pad_id,
            "id2label": {str(k): str(v) for k, v in id2label.items()},
            "sha256": {
                int8_path.name: sha256_file(int8_path),
                "tokenizer.json": sha256_file(out_dir / "tokenizer.json"),
            },
        },
    )


def export_embeddings_onnx(
    target_dir: Path,
    model_id: str = DEFAULT_EMBEDDINGS_MODEL_ID,
    opset: int = 17,
) -> Path:
    """Export and INT8-quantize intfloat/multilingual-e5-base (768-dim) to ONNX + tokenizer.json."""
    import torch
    from transformers import AutoModel, AutoTokenizer

    out_dir = target_dir / "embeddings"
    out_dir.mkdir(parents=True, exist_ok=True)
    fp32_path = out_dir / "model.fp32.onnx"
    int8_path = out_dir / "model.onnx"

    logger.info("Loading multilingual embedder %s...", model_id)
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    model = AutoModel.from_pretrained(model_id)
    model.eval()
    tokenizer.save_pretrained(str(out_dir))

    sample = tokenizer("passage: महाराष्ट्र शासन", return_tensors="pt", padding=True, truncation=True)
    input_names = ["input_ids", "attention_mask"]
    inputs: tuple[Any, ...] = (sample["input_ids"], sample["attention_mask"])
    dynamic_axes: Dict[str, Dict[int, str]] = {
        "input_ids": {0: "batch", 1: "seq"},
        "attention_mask": {0: "batch", 1: "seq"},
        "last_hidden_state": {0: "batch", 1: "seq"},
    }
    with torch.no_grad():
        torch.onnx.export(
            model,
            inputs,
            str(fp32_path),
            input_names=input_names,
            output_names=["last_hidden_state"],
            dynamic_axes=dynamic_axes,
            opset_version=opset,
            do_constant_folding=True,
        )

    _quantize_onnx_int8(fp32_path, int8_path)
    for leftover in out_dir.glob("model.fp32.onnx*"):
        leftover.unlink(missing_ok=True)

    hidden_size = int(getattr(model.config, "hidden_size", 768))
    return write_manifest(
        out_dir,
        {
            "model": "multilingual-e5-base-int8",
            "model_id": model_id,
            "model_file": int8_path.name,
            "tokenizer_file": "tokenizer.json",
            "quantization": "int8",
            "dimension": hidden_size,
            "sha256": {
                int8_path.name: sha256_file(int8_path),
                "tokenizer.json": sha256_file(out_dir / "tokenizer.json"),
            },
        },
    )


def export_stgnn_onnx(
    target_dir: Path,
    checkpoint_path: Optional[Path] = None,
    opset: int = 17,
) -> Path:
    """Export EurekaA3TGCN checkpoint to ONNX so CPU workers run inference without PyTorch."""
    import torch

    eureka_src = Path(__file__).resolve().parent.parent / "src"
    if str(eureka_src) not in sys.path:
        sys.path.insert(0, str(eureka_src))

    from eureka.processor.stgnn_dataset import build_static_district_edge_index
    from eureka.processor.stgnn_model import EurekaA3TGCN

    out_dir = target_dir / "stgnn"
    out_dir.mkdir(parents=True, exist_ok=True)
    onnx_path = out_dir / "stgnn_model.onnx"

    model = EurekaA3TGCN(in_channels=3, hidden_dim_1=32, hidden_dim_2=16, periods=12, out_features=2)
    weights_loaded = False
    if checkpoint_path and checkpoint_path.is_file():
        model.load_weights(str(checkpoint_path))
        weights_loaded = True
    else:
        logger.warning(
            "No STGNN checkpoint supplied at %s; exporting un-trained model structure.",
            checkpoint_path,
        )
    model.eval()

    edge_index_np, edge_weight_np = build_static_district_edge_index()
    sample_x = torch.zeros((36, 3, 12), dtype=torch.float32)
    sample_ei = torch.tensor(edge_index_np, dtype=torch.long)
    sample_ew = torch.tensor(edge_weight_np, dtype=torch.float32)

    with torch.no_grad():
        torch.onnx.export(
            model,
            (sample_x, sample_ei, sample_ew),
            str(onnx_path),
            input_names=["x", "edge_index", "edge_weight"],
            output_names=["predictions", "attention_weights"],
            dynamic_axes={"edge_index": {1: "num_edges"}, "edge_weight": {0: "num_edges"}},
            opset_version=opset,
            do_constant_folding=True,
        )

    return write_manifest(
        out_dir,
        {
            "model": "stgnn-a3tgcn-onnx",
            "model_file": onnx_path.name,
            "num_districts": 36,
            "in_channels": 3,
            "periods": 12,
            "out_features": 2,
            "weights_loaded": weights_loaded,
            "checkpoint_source": str(checkpoint_path) if weights_loaded else None,
            "sha256": {onnx_path.name: sha256_file(onnx_path)},
        },
    )


def parse_args(argv: Optional[Iterable[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export and INT8-quantize EUREKA ONNX models for CPU deployment."
    )
    parser.add_argument(
        "--target-dir",
        type=Path,
        default=Path("/models"),
        help="Root directory where muril/, embeddings/, and stgnn/ bundles are written.",
    )
    parser.add_argument(
        "--models",
        type=str,
        default="muril,embeddings",
        help="Comma-separated models to prepare (subset of: muril,embeddings,stgnn).",
    )
    parser.add_argument(
        "--export-stgnn",
        action="store_true",
        help="Include stgnn_model.onnx export in addition to --models.",
    )
    parser.add_argument(
        "--stgnn-checkpoint",
        type=Path,
        default=None,
        help="Optional PyTorch checkpoint (.pt) to load prior to exporting stgnn_model.onnx.",
    )
    parser.add_argument(
        "--sentiment-model",
        "--muril-model-id",
        dest="muril_model_id",
        type=str,
        default=DEFAULT_SENTIMENT_MODEL_ID,
        help="HuggingFace model ID or local path for 3-class sentiment export.",
    )
    parser.add_argument("--embeddings-model-id", type=str, default=DEFAULT_EMBEDDINGS_MODEL_ID)
    parser.add_argument("--opset", type=int, default=17)
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Iterable[str]] = None) -> List[Path]:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    args = parse_args(argv)
    selected = [item.strip().lower() for item in args.models.split(",") if item.strip()]
    if args.export_stgnn and "stgnn" not in selected:
        selected.append("stgnn")

    valid = {"muril", "embeddings", "stgnn"}
    unknown = set(selected) - valid
    if unknown:
        raise ValueError(f"Unsupported model target(s): {sorted(unknown)}")

    manifests: List[Path] = []
    for name in selected:
        if name == "muril":
            manifests.append(
                export_muril_onnx(args.target_dir, model_id=args.muril_model_id, opset=args.opset)
            )
        elif name == "embeddings":
            manifests.append(
                export_embeddings_onnx(
                    args.target_dir, model_id=args.embeddings_model_id, opset=args.opset
                )
            )
        elif name == "stgnn":
            manifests.append(
                export_stgnn_onnx(
                    args.target_dir, checkpoint_path=args.stgnn_checkpoint, opset=args.opset
                )
            )
    logger.info("Prepared %d ONNX model manifest(s): %s", len(manifests), manifests)
    return manifests


if __name__ == "__main__":
    main()
