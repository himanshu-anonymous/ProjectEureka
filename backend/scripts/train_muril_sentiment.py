"""Fine-tune and calibrate multilingual 3-class sentiment (MuRIL / XLM-R) with ONNX INT8 export.

Designed for 6 GB VRAM GPUs (e.g. RTX 3050) using fp16, batch_size=8,
gradient_accumulation_steps=4, max_length=160, and gradient checkpointing.
Includes post-training temperature scaling and selective-accuracy threshold sweep.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import math
import os
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

logger = logging.getLogger("eureka.train_muril")

LABEL_TO_ID = {"negative": 0, "neutral": 1, "positive": 2}
ID_TO_LABEL = {0: "negative", 1: "neutral", 2: "positive"}


def softmax_np(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    """Compute numerically stable temperature-scaled softmax probabilities."""
    temp = max(1e-4, float(temperature))
    scaled = np.asarray(logits, dtype=np.float64) / temp
    shifted = scaled - np.max(scaled, axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / np.sum(exp, axis=-1, keepdims=True)


def compute_nll_and_ece(
    logits: np.ndarray,
    labels: np.ndarray,
    *,
    temperature: float = 1.0,
    num_bins: int = 15,
) -> Tuple[float, float]:
    """Compute negative log-likelihood (cross-entropy) and Expected Calibration Error."""
    probs = softmax_np(logits, temperature=temperature)
    y = np.asarray(labels, dtype=np.int64)
    n = len(y)
    if n == 0:
        return 0.0, 0.0

    clipped = np.clip(probs[np.arange(n), y], 1e-12, 1.0)
    nll = float(-np.mean(np.log(clipped)))

    confidences = np.max(probs, axis=-1)
    preds = np.argmax(probs, axis=-1)
    accuracies = (preds == y).astype(np.float64)

    ece = 0.0
    bin_edges = np.linspace(0.0, 1.0, num_bins + 1)
    for b_idx in range(num_bins):
        lo, hi = bin_edges[b_idx], bin_edges[b_idx + 1]
        if b_idx == 0:
            mask = (confidences >= lo) & (confidences <= hi)
        else:
            mask = (confidences > lo) & (confidences <= hi)
        count = int(np.sum(mask))
        if count > 0:
            avg_conf = float(np.mean(confidences[mask]))
            avg_acc = float(np.mean(accuracies[mask]))
            ece += (count / n) * abs(avg_acc - avg_conf)
    return round(nll, 6), round(float(ece), 6)


def fit_temperature_scaling(
    logits: np.ndarray,
    labels: np.ndarray,
    *,
    min_temp: float = 0.1,
    max_temp: float = 10.0,
    steps: int = 199,
) -> Dict[str, Any]:
    """Find optimal scalar temperature T minimizing validation NLL."""
    logits_arr = np.asarray(logits, dtype=np.float64)
    labels_arr = np.asarray(labels, dtype=np.int64)
    before_nll, before_ece = compute_nll_and_ece(logits_arr, labels_arr, temperature=1.0)

    # Coarse log-spaced + linear sweep followed by local refinement
    grid = np.unique(
        np.concatenate(
            [
                np.linspace(min_temp, 2.5, max(20, steps // 2)),
                np.geomspace(0.2, max_temp, max(20, steps // 2)),
            ]
        )
    )
    best_t = 1.0
    best_nll = float("inf")
    for candidate in grid:
        cand_nll, _ = compute_nll_and_ece(logits_arr, labels_arr, temperature=float(candidate))
        if cand_nll < best_nll:
            best_nll = cand_nll
            best_t = float(candidate)

    fine_lo = max(min_temp, best_t * 0.8)
    fine_hi = min(max_temp, best_t * 1.2)
    for candidate in np.linspace(fine_lo, fine_hi, 81):
        cand_nll, _ = compute_nll_and_ece(logits_arr, labels_arr, temperature=float(candidate))
        if cand_nll < best_nll:
            best_nll = cand_nll
            best_t = float(candidate)

    after_nll, after_ece = compute_nll_and_ece(logits_arr, labels_arr, temperature=best_t)
    return {
        "temperature": round(best_t, 4),
        "nll_before": before_nll,
        "nll_after": after_nll,
        "ece_before": before_ece,
        "ece_after": after_ece,
    }


def sweep_selective_threshold(
    probs: np.ndarray,
    labels: np.ndarray,
    *,
    target_accuracy: float = 0.98,
    min_threshold: float = 0.50,
    max_threshold: float = 0.99,
    step: float = 0.01,
) -> Dict[str, Any]:
    """Sweep confidence thresholds [0.50..0.99] to meet target selective accuracy cleanly.

    Selects the lowest threshold achieving selective_accuracy >= target_accuracy
    (maximizing accepted sample coverage), or falls back to the highest accuracy
    threshold if target_accuracy is unreachable.
    """
    probs_arr = np.asarray(probs, dtype=np.float64)
    labels_arr = np.asarray(labels, dtype=np.int64)
    total = len(labels_arr)
    if total == 0:
        return {
            "recommended_threshold": round(min_threshold, 2),
            "target_accuracy": target_accuracy,
            "target_met": False,
            "selective_accuracy": 0.0,
            "coverage": 0.0,
            "abstention_rate": 1.0,
            "accepted_count": 0,
            "total_count": 0,
            "curve": [],
        }

    confidences = np.max(probs_arr, axis=-1)
    preds = np.argmax(probs_arr, axis=-1)
    correct = preds == labels_arr

    thresholds = np.round(np.arange(min_threshold, max_threshold + (step * 0.5), step), 4)
    curve: List[Dict[str, Any]] = []
    qualifying: List[Dict[str, Any]] = []

    for thr in thresholds:
        mask = confidences >= float(thr)
        accepted = int(np.sum(mask))
        if accepted == 0:
            continue
        sel_acc = float(np.mean(correct[mask]))
        cov = accepted / total
        entry = {
            "threshold": float(thr),
            "selective_accuracy": round(sel_acc, 6),
            "coverage": round(cov, 6),
            "abstention_rate": round(1.0 - cov, 6),
            "accepted_count": accepted,
            "total_count": total,
        }
        curve.append(entry)
        if sel_acc >= target_accuracy:
            qualifying.append(entry)

    if qualifying:
        # Highest coverage (lowest qualifying threshold), breaking ties by higher accuracy
        best = max(qualifying, key=lambda item: (item["coverage"], item["selective_accuracy"]))
        target_met = True
    elif curve:
        best = max(curve, key=lambda item: (item["selective_accuracy"], item["coverage"]))
        target_met = False
    else:
        best = {
            "threshold": float(max_threshold),
            "selective_accuracy": 0.0,
            "coverage": 0.0,
            "abstention_rate": 1.0,
            "accepted_count": 0,
            "total_count": total,
        }
        target_met = False

    return {
        "recommended_threshold": round(float(best["threshold"]), 2),
        "target_accuracy": target_accuracy,
        "target_met": target_met,
        "selective_accuracy": best["selective_accuracy"],
        "coverage": best["coverage"],
        "abstention_rate": best["abstention_rate"],
        "accepted_count": best["accepted_count"],
        "total_count": total,
        "curve": curve,
    }


def _normalize_label_str(raw: Any) -> Optional[int]:
    val = str(raw or "").strip().lower()
    if val in LABEL_TO_ID:
        return LABEL_TO_ID[val]
    if val in {"neg", "label_0", "0"}:
        return 0
    if val in {"neu", "label_1", "1"}:
        return 1
    if val in {"pos", "label_2", "2"}:
        return 2
    return None


def load_training_records(
    *,
    data_path: Optional[Path] = None,
    from_postgres: bool = False,
    hf_datasets: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Load labeled (text, label_id, language) rows from CSV/JSONL, Postgres, or HF."""
    records: List[Dict[str, Any]] = []

    if data_path is not None and data_path.is_file():
        if data_path.suffix.lower() == ".jsonl":
            for line in data_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                lbl = _normalize_label_str(row.get("label") or row.get("sentiment_label"))
                txt = str(row.get("text") or row.get("summary") or "").strip()
                if txt and lbl is not None:
                    records.append({"text": txt, "label": lbl, "language": row.get("language", "mr")})
        else:
            with data_path.open("r", encoding="utf-8") as handle:
                for row in csv.DictReader(handle):
                    lbl = _normalize_label_str(row.get("label") or row.get("sentiment_label"))
                    txt = str(row.get("text") or row.get("summary") or "").strip()
                    if txt and lbl is not None:
                        records.append({"text": txt, "label": lbl, "language": row.get("language", "mr")})

    if from_postgres:
        eureka_src = Path(__file__).resolve().parent.parent / "src"
        if str(eureka_src) not in sys.path:
            sys.path.insert(0, str(eureka_src))
        from sqlalchemy import select
        from eureka.core.database import sync_db_context
        from eureka.models.orm import CanonicalEvent, HumanReviewAction

        with sync_db_context() as session:
            overrides: Dict[str, int] = {}
            override_rows = session.execute(
                select(HumanReviewAction).where(HumanReviewAction.action_taken == "LABEL_OVERRIDE")
            ).scalars().all()
            for act in override_rows:
                lbl = _normalize_label_str(act.new_state)
                if lbl is not None:
                    overrides[str(act.entity_id)] = lbl

            ev_rows = session.execute(select(CanonicalEvent)).scalars().all()
            for ev in ev_rows:
                lbl = overrides.get(str(ev.id), _normalize_label_str(ev.sentiment_label))
                txt = f"{ev.title or ''}. {ev.summary or ''}".strip()
                lang = ev.primary_language.value if hasattr(ev.primary_language, "value") else str(ev.primary_language or "mr")
                if txt and lbl is not None:
                    records.append({"text": txt, "label": lbl, "language": lang})

    for ds_spec in (hf_datasets or []):
        from datasets import load_dataset

        parts = [p.strip() for p in ds_spec.split(":", 1)]
        ds_name = parts[0]
        subset = parts[1] if len(parts) > 1 else None
        ds = load_dataset(ds_name, subset, split="train") if subset else load_dataset(ds_name, split="train")
        for row in ds:
            txt = str(row.get("text") or row.get("sentence") or "").strip()
            lbl = _normalize_label_str(row.get("label"))
            if txt and lbl is not None:
                records.append({"text": txt, "label": lbl, "language": str(row.get("language") or "indic")})

    return records


def compute_class_weights(labels: Sequence[int], num_classes: int = 3) -> np.ndarray:
    """Inverse-frequency balanced class weights for imbalanced sentiment corpora."""
    counts = Counter(labels)
    total = max(1, len(labels))
    weights = np.ones(num_classes, dtype=np.float32)
    for cls_id in range(num_classes):
        c = counts.get(cls_id, 0)
        weights[cls_id] = total / (num_classes * c) if c > 0 else 1.0
    # Normalize mean weight to 1.0 for stable LR dynamics
    return (weights / np.mean(weights)).astype(np.float32)


def train_and_calibrate_muril(args: argparse.Namespace) -> Dict[str, Any]:
    """Execute 6 GB VRAM-safe fine-tuning, calibration, threshold sweep, and INT8 ONNX export."""
    import torch
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from sklearn.metrics import f1_score
    from sklearn.model_selection import train_test_split
    from torch.utils.data import DataLoader, Dataset
    from transformers import (
        AutoModelForSequenceClassification,
        AutoTokenizer,
        get_cosine_schedule_with_warmup,
    )

    records = load_training_records(
        data_path=args.data_path,
        from_postgres=args.from_postgres,
        hf_datasets=args.hf_datasets,
    )
    if len(records) < 30:
        raise ValueError(
            f"Found only {len(records)} labeled examples; supply --data-path, --from-postgres, "
            "or --hf-datasets with >=30 labeled examples."
        )

    texts = [r["text"] for r in records]
    labels = [int(r["label"]) for r in records]
    indices = np.arange(len(records))
    stratify = labels if min(Counter(labels).values()) >= 3 else None

    train_idx, temp_idx = train_test_split(
        indices,
        test_size=args.val_ratio + args.test_ratio,
        random_state=args.seed,
        stratify=stratify,
    )
    rel_test = args.test_ratio / max(1e-6, args.val_ratio + args.test_ratio)
    temp_labels = [labels[i] for i in temp_idx]
    temp_strat = temp_labels if min(Counter(temp_labels).values()) >= 2 else None
    val_idx, test_idx = train_test_split(
        temp_idx,
        test_size=rel_test,
        random_state=args.seed,
        stratify=temp_strat,
    )

    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    model = AutoModelForSequenceClassification.from_pretrained(
        args.base_model,
        num_labels=3,
        id2label={0: "negative", 1: "neutral", 2: "positive"},
        label2id=LABEL_TO_ID,
    )
    if args.gradient_checkpointing and hasattr(model, "gradient_checkpointing_enable"):
        model.gradient_checkpointing_enable()

    class _TextDataset(Dataset):
        def __init__(self, split_indices: np.ndarray):
            self.items = [(texts[i], labels[i]) for i in split_indices]

        def __len__(self) -> int:
            return len(self.items)

        def __getitem__(self, idx: int) -> Tuple[str, int]:
            return self.items[idx]

    def _collate(batch: List[Tuple[str, int]]) -> Dict[str, torch.Tensor]:
        enc = tokenizer(
            [item[0] for item in batch],
            padding=True,
            truncation=True,
            max_length=args.max_length,
            return_tensors="pt",
        )
        enc["labels"] = torch.tensor([item[1] for item in batch], dtype=torch.long)
        return enc

    train_loader = DataLoader(_TextDataset(train_idx), batch_size=args.batch_size, shuffle=True, collate_fn=_collate)
    val_loader = DataLoader(_TextDataset(val_idx), batch_size=args.batch_size * 2, shuffle=False, collate_fn=_collate)
    test_loader = DataLoader(_TextDataset(test_idx), batch_size=args.batch_size * 2, shuffle=False, collate_fn=_collate)

    device = torch.device("cuda" if torch.cuda.is_available() and not args.cpu_only else "cpu")
    use_fp16 = bool(args.fp16 and device.type == "cuda")
    model.to(device)

    cls_weights = torch.tensor(compute_class_weights([labels[i] for i in train_idx]), device=device)
    loss_fn = torch.nn.CrossEntropyLoss(weight=cls_weights)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)

    total_steps = max(1, math.ceil(len(train_loader) / max(1, args.grad_accum)) * args.epochs)
    scheduler = get_cosine_schedule_with_warmup(optimizer, num_warmup_steps=max(1, total_steps // 10), num_training_steps=total_steps)
    scaler = torch.amp.GradScaler("cuda", enabled=use_fp16)

    out_dir = args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    best_ckpt = out_dir / "best_model_pt"
    best_f1 = -1.0
    no_improve = 0

    def _collect_logits(loader: DataLoader) -> Tuple[np.ndarray, np.ndarray]:
        model.eval()
        all_logits, all_y = [], []
        with torch.no_grad():
            for batch in loader:
                batch_y = batch.pop("labels").numpy()
                inputs = {k: v.to(device) for k, v in batch.items()}
                with torch.amp.autocast("cuda", enabled=use_fp16):
                    out = model(**inputs)
                all_logits.append(out.logits.float().cpu().numpy())
                all_y.append(batch_y)
        return np.concatenate(all_logits, axis=0), np.concatenate(all_y, axis=0)

    for epoch in range(1, args.epochs + 1):
        model.train()
        optimizer.zero_grad()
        running_loss = 0.0
        for step_idx, batch in enumerate(train_loader, start=1):
            batch_y = batch.pop("labels").to(device)
            inputs = {k: v.to(device) for k, v in batch.items()}
            with torch.amp.autocast("cuda", enabled=use_fp16):
                logits = model(**inputs).logits
                loss = loss_fn(logits, batch_y) / max(1, args.grad_accum)
            scaler.scale(loss).backward()
            running_loss += float(loss.item()) * max(1, args.grad_accum)

            if step_idx % args.grad_accum == 0 or step_idx == len(train_loader):
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                scaler.step(optimizer)
                scaler.update()
                optimizer.zero_grad()
                scheduler.step()

        val_logits, val_y = _collect_logits(val_loader)
        val_preds = np.argmax(val_logits, axis=-1)
        val_f1 = float(f1_score(val_y, val_preds, average="macro"))
        logger.info("Epoch %d/%d | loss=%.4f val_macro_f1=%.4f", epoch, args.epochs, running_loss / max(1, len(train_loader)), val_f1)
        if val_f1 > best_f1:
            best_f1 = val_f1
            no_improve = 0
            model.save_pretrained(best_ckpt)
            tokenizer.save_pretrained(best_ckpt)
        else:
            no_improve += 1
            if no_improve >= args.patience:
                logger.info("Early stopping triggered after %d epochs without F1 gain.", no_improve)
                break

    best_model = AutoModelForSequenceClassification.from_pretrained(best_ckpt).to(device)
    model = best_model
    val_logits, val_y = _collect_logits(val_loader)
    test_logits, test_y = _collect_logits(test_loader)

    calibration = fit_temperature_scaling(val_logits, val_y)
    val_probs = softmax_np(val_logits, temperature=calibration["temperature"])
    test_probs = softmax_np(test_logits, temperature=calibration["temperature"])
    sweep = sweep_selective_threshold(test_probs, test_y, target_accuracy=args.target_selective_accuracy)
    val_raw_acc = float(np.mean(np.argmax(val_probs, axis=-1) == val_y)) if len(val_y) else 0.0
    test_raw_acc = float(np.mean(np.argmax(test_probs, axis=-1) == test_y)) if len(test_y) else 0.0

    # Export ONNX FP32 -> INT8 on CPU for clean deployment compatibility
    tokenizer.save_pretrained(out_dir)
    model_cpu = best_model.to("cpu").eval()
    sample = tokenizer(["महाराष्ट्र शासन विकास कार्य"], padding="max_length", truncation=True, max_length=min(32, args.max_length), return_tensors="pt")
    input_names = ["input_ids", "attention_mask"]
    onnx_args = [sample["input_ids"], sample["attention_mask"]]
    dynamic_axes = {"input_ids": {0: "batch", 1: "seq"}, "attention_mask": {0: "batch", 1: "seq"}, "logits": {0: "batch"}}
    if "token_type_ids" in sample:
        input_names.append("token_type_ids")
        onnx_args.append(sample["token_type_ids"])
        dynamic_axes["token_type_ids"] = {0: "batch", 1: "seq"}

    fp32_onnx = out_dir / "model.fp32.onnx"
    int8_onnx = out_dir / "model.onnx"
    with torch.no_grad():
        export_kwargs = {}
        if "dynamo" in __import__("inspect").signature(torch.onnx.export).parameters:
            export_kwargs["dynamo"] = False
        torch.onnx.export(
            model_cpu,
            tuple(onnx_args),
            str(fp32_onnx),
            input_names=input_names,
            output_names=["logits"],
            dynamic_axes=dynamic_axes,
            opset_version=17,
            do_constant_folding=True,
            **export_kwargs,
        )
    quantize_dynamic(model_input=str(fp32_onnx), model_output=str(int8_onnx), weight_type=QuantType.QInt8)
    for leftover in out_dir.glob("model.fp32.onnx*"):
        leftover.unlink(missing_ok=True)

    pad_token = tokenizer.pad_token or "[PAD]"
    pad_id = int(tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0)
    manifest = {
        "model": "muril-sentiment-calibrated-int8",
        "model_id": args.base_model,
        "model_file": int8_onnx.name,
        "tokenizer_file": "tokenizer.json",
        "quantization": "int8",
        "pad_token": pad_token,
        "pad_id": pad_id,
        "id2label": {str(k): v for k, v in ID_TO_LABEL.items()},
        "temperature": calibration["temperature"],
        "recommended_confidence_threshold": sweep["recommended_threshold"],
        "selective_accuracy_at_threshold": sweep["selective_accuracy"],
        "coverage_at_threshold": sweep["coverage"],
        "sha256": {
            int8_onnx.name: hashlib.sha256(int8_onnx.read_bytes()).hexdigest(),
            "tokenizer.json": hashlib.sha256((out_dir / "tokenizer.json").read_bytes()).hexdigest()
            if (out_dir / "tokenizer.json").is_file()
            else None,
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    report = {
        "base_model": args.base_model,
        "dataset_sizes": {"train": len(train_idx), "val": len(val_idx), "test": len(test_idx)},
        "best_val_macro_f1": round(best_f1, 6),
        "val_raw_accuracy": round(val_raw_acc, 6),
        "test_macro_f1": round(float(f1_score(test_y, np.argmax(test_probs, axis=-1), average="macro")), 6),
        "test_raw_accuracy": round(test_raw_acc, 6),
        "calibration": calibration,
        "selective_threshold_sweep": sweep,
        "output_dir": str(out_dir),
    }
    (out_dir / "eval_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fine-tune and calibrate MuRIL/XLM-R sentiment on 6GB VRAM.")
    parser.add_argument("--base-model", type=str, default="google/muril-base-cased")
    parser.add_argument("--data-path", type=Path, default=None)
    parser.add_argument("--from-postgres", action="store_true")
    parser.add_argument("--hf-datasets", nargs="*", default=[])
    parser.add_argument("--output-dir", type=Path, default=Path("/models/muril"))
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--max-length", type=int, default=160)
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--patience", type=int, default=2)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    parser.add_argument("--test-ratio", type=float, default=0.15)
    parser.add_argument("--target-selective-accuracy", type=float, default=0.98)
    parser.add_argument("--fp16", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--gradient-checkpointing", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--cpu-only", action="store_true")
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Sequence[str]] = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    args = parse_args(argv)
    report = train_and_calibrate_muril(args)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
