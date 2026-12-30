"""Train or run the StGNN forecast using live PostgreSQL temporal data."""

import argparse
import json
import sys
from pathlib import Path

# Ensure eureka is on sys.path
eureka_src = Path(__file__).resolve().parent.parent / "src"
if str(eureka_src) not in sys.path:
    sys.path.insert(0, str(eureka_src))

from eureka.processor.stgnn_dataset import EurekaTemporalDatasetBuilder
from eureka.processor.stgnn_model import EurekaA3TGCN
from eureka.processor.stgnn_trainer import (
    DEFAULT_WEIGHTS_PATH,
    HAS_TORCH,
    StGNNTrainer,
    infer_risk_diffusion,
)

DEFAULT_FORECAST_PATH = Path(__file__).resolve().parent.parent / "artifacts" / "stgnn_forecast.json"


def main():
    parser = argparse.ArgumentParser(description="Run StGNN forecasting.")
    parser.add_argument("--demo", action="store_true", help="Use synthetic demonstration data.")
    parser.add_argument("--checkpoint", type=Path, help="Use this trained model checkpoint instead of training.")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_FORECAST_PATH,
        help="Write the forecast JSON to this path.",
    )
    parser.add_argument("--snapshots", type=int, default=40, help="Maximum observed temporal training snapshots.")
    parser.add_argument("--epochs", type=int, default=20, help="Training epochs when no checkpoint is supplied.")
    args = parser.parse_args()

    if not HAS_TORCH:
        raise RuntimeError("PyTorch is required for StGNN training and inference.")

    builder = EurekaTemporalDatasetBuilder(periods=12, forecast_horizon_hours=6)
    if args.demo:
        dataset = builder.generate_synthetic_historical_signal(num_snapshots=args.snapshots, seed=42)
        provenance = "synthetic_demo"
    else:
        dataset = builder.build_dataset_from_postgres(num_snapshots=args.snapshots)
        provenance = "live_temporal_db"

    model = EurekaA3TGCN(in_channels=3, hidden_dim_1=32, hidden_dim_2=16, periods=12, out_features=2)
    trainer = StGNNTrainer(model=model, learning_rate=0.005, weight_decay=1e-4)
    training_metrics = None

    if args.checkpoint:
        if not args.checkpoint.is_file():
            raise FileNotFoundError(f"StGNN checkpoint does not exist: {args.checkpoint}")
        model.load_weights(str(args.checkpoint))
    else:
        training_metrics = trainer.train_pipeline(
            dataset=dataset,
            epochs=args.epochs,
            test_ratio=0.2,
            val_ratio=0.1,
            save_path=str(DEFAULT_WEIGHTS_PATH),
        )
        model.load_weights(str(DEFAULT_WEIGHTS_PATH))

    forecast = infer_risk_diffusion(dataset, model=model, source_provenance=provenance)
    risk_scores = [district["risk_score"] for district in forecast["district_risk_matrix"]]
    forecast["summary_metrics"] = {
        "district_count": len(risk_scores),
        "mean_risk_score": round(sum(risk_scores) / len(risk_scores), 4),
        "max_risk_score": max(risk_scores),
        "training": training_metrics,
    }

    output = json.dumps(forecast, indent=2)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(output + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
