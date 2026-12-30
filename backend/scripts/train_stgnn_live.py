"""Walk-Forward Chronological Training, Baseline Benchmark, and ONNX Export for EurekaA3TGCN.

Builds live 36-district temporal snapshots from PostgreSQL + Neo4j adjacency,
evaluates strict walk-forward splits (zero temporal leakage) against a naive
persistence baseline (MAE, RMSE, Spearman rank correlation, Top-K high-risk recall),
and exports `stgnn_model.onnx` + `manifest.json` compatible with `OnnxStgnnInferenceEngine`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

logger = logging.getLogger("eureka.train_stgnn_live")


def build_walk_forward_folds(
    snapshots: Sequence[Any],
    *,
    n_folds: int = 3,
    min_train: int = 6,
    val_size: int = 2,
    test_size: int = 2,
) -> List[Dict[str, Any]]:
    """Construct strictly expanding chronological walk-forward folds (zero leakage).

    Every fold guarantees `max_train_idx < min_val_idx` and `max_val_idx < min_test_idx`.
    """
    total = len(snapshots)
    min_required = min_train + val_size + test_size
    if total < min_required:
        raise ValueError(
            f"Need at least {min_required} chronological snapshots for walk-forward evaluation; got {total}."
        )

    folds: List[Dict[str, Any]] = []
    available_span = total - min_required
    max_folds = max(1, min(int(n_folds), available_span + 1))

    # Evenly space test window start indices up to `total - test_size`
    if max_folds == 1:
        test_starts = [total - test_size]
    else:
        raw_starts = np.linspace(min_train + val_size, total - test_size, max_folds)
        test_starts = sorted({int(round(pos)) for pos in raw_starts})

    for fold_idx, test_start in enumerate(test_starts, start=1):
        val_start = test_start - val_size
        if val_start < min_train:
            continue
        test_end = min(total, test_start + test_size)
        folds.append(
            {
                "fold": fold_idx,
                "train_indices": list(range(0, val_start)),
                "val_indices": list(range(val_start, test_start)),
                "test_indices": list(range(test_start, test_end)),
                "train": list(snapshots[:val_start]),
                "val": list(snapshots[val_start:test_start]),
                "test": list(snapshots[test_start:test_end]),
            }
        )

    if not folds:
        raise ValueError("Unable to construct any valid chronological walk-forward fold.")
    return folds


def _to_risk_vector(matrix_or_tensor: np.ndarray) -> np.ndarray:
    arr = np.asarray(matrix_or_tensor, dtype=np.float64)
    norm_vol = np.clip(arr[:, 0] / 300.0, 0.0, 1.0)
    norm_rumors = np.clip(arr[:, 1] / 15.0, 0.0, 1.0) if arr.shape[1] > 1 else np.zeros(arr.shape[0])
    return np.clip(0.4 * norm_vol + 0.6 * norm_rumors, 0.0, 1.0)


def _rank_array(values: np.ndarray) -> np.ndarray:
    """Average-tie rank array for Spearman correlation without SciPy."""
    arr = np.asarray(values, dtype=np.float64)
    n = len(arr)
    order = np.argsort(arr, kind="mergesort")
    ranks = np.empty(n, dtype=np.float64)
    i = 0
    while i < n:
        j = i + 1
        while j < n and arr[order[j]] == arr[order[i]]:
            j += 1
        avg_rank = 0.5 * (i + j - 1) + 1.0
        ranks[order[i:j]] = avg_rank
        i = j
    return ranks


def spearman_correlation(pred: np.ndarray, target: np.ndarray) -> float:
    """Compute Spearman rank correlation safely for constant or general vectors."""
    a = np.asarray(pred, dtype=np.float64).ravel()
    b = np.asarray(target, dtype=np.float64).ravel()
    if len(a) < 2 or np.allclose(a, a[0]) or np.allclose(b, b[0]):
        return 0.0
    ra = _rank_array(a)
    rb = _rank_array(b)
    ra_c = ra - np.mean(ra)
    rb_c = rb - np.mean(rb)
    denom = float(np.sqrt(np.sum(ra_c ** 2) * np.sum(rb_c ** 2)))
    return round(float(np.sum(ra_c * rb_c) / denom), 4) if denom > 1e-12 else 0.0


def compute_regression_and_risk_metrics(
    preds_list: Sequence[np.ndarray],
    targets_list: Sequence[np.ndarray],
    *,
    top_k: int = 5,
) -> Dict[str, float]:
    """Compute MAE, RMSE, Spearman risk-rank correlation, and Top-K district recall."""
    if not preds_list or not targets_list:
        return {"mae": 0.0, "rmse": 0.0, "spearman": 0.0, "top_k_recall": 0.0}

    preds_stack = np.asarray(preds_list, dtype=np.float64)
    targets_stack = np.asarray(targets_list, dtype=np.float64)
    diff = preds_stack - targets_stack
    mae = float(np.mean(np.abs(diff)))
    rmse = float(math.sqrt(np.mean(diff ** 2)))

    spearman_scores: List[float] = []
    recalls: List[float] = []
    k = max(1, int(top_k))
    for pred_mat, targ_mat in zip(preds_stack, targets_stack):
        pred_risk = _to_risk_vector(pred_mat)
        targ_risk = _to_risk_vector(targ_mat)
        spearman_scores.append(spearman_correlation(pred_risk, targ_risk))
        top_pred = set(np.argsort(pred_risk)[-k:].tolist())
        top_targ = set(np.argsort(targ_risk)[-k:].tolist())
        recalls.append(len(top_pred & top_targ) / float(k))

    return {
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "spearman": round(float(np.mean(spearman_scores)), 4),
        "top_k_recall": round(float(np.mean(recalls)), 4),
    }


def naive_persistence_baseline(test_snapshots: Sequence[Any]) -> Dict[str, float]:
    """Benchmark baseline predicting next bucket equal to latest observed volume & rumors."""
    preds: List[np.ndarray] = []
    targets: List[np.ndarray] = []
    for snap in test_snapshots:
        x_np = snap.x.cpu().numpy() if hasattr(snap.x, "cpu") else np.asarray(snap.x, dtype=np.float32)
        y_np = snap.y.cpu().numpy() if hasattr(snap.y, "cpu") else np.asarray(snap.y, dtype=np.float32)
        last_vol = x_np[:, 0, -1]
        last_rumors = x_np[:, 2, -1] if x_np.shape[1] > 2 else np.zeros_like(last_vol)
        preds.append(np.column_stack([last_vol, last_rumors]).astype(np.float32))
        targets.append(y_np)
    return compute_regression_and_risk_metrics(preds, targets)


def _resolve_as_of_timestamp(raw_as_of: str, session) -> Optional[datetime]:
    cleaned = (raw_as_of or "").strip().lower()
    if not cleaned or cleaned == "now":
        return None
    if cleaned == "auto":
        from sqlalchemy import func, select
        from eureka.models.orm import CanonicalEvent

        max_ts = session.execute(select(func.max(CanonicalEvent.first_detected_at))).scalar()
        if max_ts is None:
            return None
        if max_ts.tzinfo is None:
            max_ts = max_ts.replace(tzinfo=timezone.utc)
        return max_ts
    parsed = datetime.fromisoformat(raw_as_of)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def train_walk_forward_stgnn(args: argparse.Namespace) -> Dict[str, Any]:
    """Run walk-forward STGNN training over live PostgreSQL temporal snapshots and export ONNX."""
    import torch

    eureka_src = Path(__file__).resolve().parent.parent / "src"
    if str(eureka_src) not in sys.path:
        sys.path.insert(0, str(eureka_src))

    from eureka.processor.stgnn_dataset import EurekaTemporalDatasetBuilder, StaticGraphTemporalSignal
    from eureka.processor.stgnn_model import EurekaA3TGCN
    from eureka.processor.stgnn_trainer import StGNNTrainer

    anchor_ts = None
    if getattr(args, "npz_path", None) is not None:
        loaded = np.load(args.npz_path)
        dataset = StaticGraphTemporalSignal(
            edge_index=loaded["edge_index"],
            edge_weight=loaded["edge_weight"],
            features=list(loaded["features"]),
            targets=list(loaded["targets"]),
        )
    else:
        from eureka.core.database import sync_db_context

        with sync_db_context() as session:
            anchor_ts = _resolve_as_of_timestamp(args.as_of, session)
            builder = EurekaTemporalDatasetBuilder(
                periods=args.periods,
                forecast_horizon_hours=args.horizon_hours,
                driver_service=None,
            )
            dataset = builder.build_dataset_from_postgres(
                num_snapshots=args.num_snapshots,
                bucket_hours=args.bucket_hours,
                now=anchor_ts,
                session=session,
            )

    snapshots = list(dataset)
    folds = build_walk_forward_folds(
        snapshots,
        n_folds=args.n_folds,
        min_train=args.min_train_snapshots,
        val_size=args.val_snapshots,
        test_size=args.test_snapshots,
    )

    out_dir = args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    best_checkpoint = out_dir / "stgnn_best.pt"
    best_test_rmse = float("inf")
    fold_reports: List[Dict[str, Any]] = []

    for fold in folds:
        fold_ckpt = out_dir / f"stgnn_fold_{fold['fold']}.pt"
        model = EurekaA3TGCN(in_channels=3, hidden_dim_1=32, hidden_dim_2=16, periods=args.periods, out_features=2)
        trainer = StGNNTrainer(model=model, learning_rate=args.lr, weight_decay=args.weight_decay)
        optimizer = torch.optim.Adam(trainer.model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
        scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, mode="min", factor=0.5, patience=3)

        best_val_rmse = float("inf")
        for _epoch in range(1, args.epochs + 1):
            trainer.train_epoch(fold["train"], optimizer)
            val_stats = trainer.evaluate(fold["val"])
            scheduler.step(val_stats["mse"])
            if val_stats["rmse"] < best_val_rmse:
                best_val_rmse = val_stats["rmse"]
                trainer.model.save_weights(str(fold_ckpt))

        trainer.model.load_weights(str(fold_ckpt))
        trainer.model.eval()
        preds_list, targets_list = [], []
        with torch.no_grad():
            for snap in fold["test"]:
                p, _ = trainer.model(
                    snap.x.to(trainer.device),
                    snap.edge_index.to(trainer.device),
                    snap.edge_attr.to(trainer.device) if snap.edge_attr is not None else None,
                )
                preds_list.append(p.cpu().numpy())
                y_np = snap.y.cpu().numpy() if hasattr(snap.y, "cpu") else np.asarray(snap.y)
                targets_list.append(y_np)

        stgnn_metrics = compute_regression_and_risk_metrics(preds_list, targets_list, top_k=args.top_k)
        baseline_metrics = naive_persistence_baseline(fold["test"])
        fold_reports.append(
            {
                "fold": fold["fold"],
                "train_count": len(fold["train"]),
                "val_count": len(fold["val"]),
                "test_count": len(fold["test"]),
                "stgnn_test_metrics": stgnn_metrics,
                "persistence_baseline_metrics": baseline_metrics,
            }
        )
        if stgnn_metrics["rmse"] < best_test_rmse:
            best_test_rmse = stgnn_metrics["rmse"]
            best_checkpoint.write_bytes(fold_ckpt.read_bytes())

    # Export ONNX model compatible with OnnxStgnnInferenceEngine
    onnx_path = out_dir / "stgnn_model.onnx"
    export_model = EurekaA3TGCN(in_channels=3, hidden_dim_1=32, hidden_dim_2=16, periods=args.periods, out_features=2)
    export_model.load_weights(str(best_checkpoint))
    export_model.eval()

    sample_x = torch.zeros((36, 3, args.periods), dtype=torch.float32)
    sample_ei = torch.tensor(dataset.edge_index, dtype=torch.long)
    sample_ew = torch.tensor(dataset.edge_weight, dtype=torch.float32)
    with torch.no_grad():
        export_kwargs = {}
        if "dynamo" in __import__("inspect").signature(torch.onnx.export).parameters:
            export_kwargs["dynamo"] = False
        torch.onnx.export(
            export_model,
            (sample_x, sample_ei, sample_ew),
            str(onnx_path),
            input_names=["x", "edge_index", "edge_weight"],
            output_names=["predictions", "attention_weights"],
            dynamic_axes={"edge_index": {1: "num_edges"}, "edge_weight": {0: "num_edges"}},
            opset_version=17,
            do_constant_folding=True,
            **export_kwargs,
        )

    mean_stgnn_rmse = round(float(np.mean([f["stgnn_test_metrics"]["rmse"] for f in fold_reports])), 4)
    mean_base_rmse = round(float(np.mean([f["persistence_baseline_metrics"]["rmse"] for f in fold_reports])), 4)
    mean_stgnn_mae = round(float(np.mean([f["stgnn_test_metrics"]["mae"] for f in fold_reports])), 4)
    mean_base_mae = round(float(np.mean([f["persistence_baseline_metrics"]["mae"] for f in fold_reports])), 4)
    mean_stgnn_spearman = round(float(np.mean([f["stgnn_test_metrics"]["spearman"] for f in fold_reports])), 4)
    mean_stgnn_topk = round(float(np.mean([f["stgnn_test_metrics"]["top_k_recall"] for f in fold_reports])), 4)
    manifest = {
        "model": "stgnn-a3tgcn-onnx",
        "model_file": onnx_path.name,
        "num_districts": 36,
        "feature_schema": {
            "in_channels": 3,
            "channels": ["event_volume", "mean_sentiment", "active_rumor_count"],
            "periods": args.periods,
            "out_features": 2,
            "targets": ["forecast_volume", "forecast_rumor_count"],
        },
        "weights_loaded": True,
        "checkpoint_source": str(best_checkpoint),
        "walk_forward_summary": {
            "folds": len(fold_reports),
            "mean_stgnn_rmse": mean_stgnn_rmse,
            "mean_persistence_rmse": mean_base_rmse,
        },
        "sha256": {onnx_path.name: hashlib.sha256(onnx_path.read_bytes()).hexdigest()},
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    report = {
        "total_snapshots": len(snapshots),
        "bucket_hours": args.bucket_hours,
        "as_of": anchor_ts.isoformat() if anchor_ts else "npz",
        "folds": fold_reports,
        "best_test_rmse": best_test_rmse,
        "mean_stgnn_rmse": mean_stgnn_rmse,
        "mean_persistence_rmse": mean_base_rmse,
        "mean_stgnn_mae": mean_stgnn_mae,
        "mean_persistence_mae": mean_base_mae,
        "mean_stgnn_spearman": mean_stgnn_spearman,
        "mean_stgnn_top_k_recall": mean_stgnn_topk,
        "onnx_model_path": str(onnx_path),
    }
    (out_dir / "stgnn_eval_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Train EurekaA3TGCN via walk-forward CV and export ONNX.")
    parser.add_argument("--output-dir", type=Path, default=Path("/models/stgnn"))
    parser.add_argument("--npz-path", type=Path, default=None, help="Optional offline .npz exported snapshots path.")
    parser.add_argument("--num-snapshots", type=int, default=40)
    parser.add_argument("--bucket-hours", type=int, default=24)
    parser.add_argument("--periods", type=int, default=12)
    parser.add_argument("--horizon-hours", type=int, default=6)
    parser.add_argument("--as-of", type=str, default="auto", help="'auto' (max event ts), 'now', or ISO timestamp.")
    parser.add_argument("--n-folds", type=int, default=3)
    parser.add_argument("--min-train-snapshots", type=int, default=6)
    parser.add_argument("--val-snapshots", type=int, default=2)
    parser.add_argument("--test-snapshots", type=int, default=2)
    parser.add_argument("--epochs", type=int, default=25)
    parser.add_argument("--lr", type=float, default=0.005)
    parser.add_argument("--weight-decay", type=float, default=1e-4)
    parser.add_argument("--top-k", type=int, default=5)
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Sequence[str]] = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    args = parse_args(argv)
    report = train_walk_forward_stgnn(args)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
