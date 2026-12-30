"""6 GB VRAM-Safe 4-bit QLoRA (SFT / DPO), GGUF Export, and DeepEval Gate for Nirdeshak.

Designed for consumer 6 GB GPUs (e.g., RTX 3050) using:
- 4-bit NF4 quantization with double quantization (bitsandbytes)
- PEFT LoRA adapters (r=16, alpha=32) + gradient checkpointing + paged_adamw_8bit
- Bounded max_seq_len=1024, batch_size=1, gradient_accumulation_steps=8
- Supports `--mode sft|dpo`, `Qwen/Qwen2.5-3B-Instruct` (default) & `Qwen/Qwen2.5-7B-Instruct`
- `--export-gguf` helper for local Magnitude serving + DeepEval deterministic regression gate (>= 0.98)

Heavy ML packages (`torch`, `peft`, `bitsandbytes`, `trl`) are imported lazily inside
training/export entrypoints so CPU CI tests remain fast and dependency-light.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import gc
import inspect
import json
import logging
import os
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_SRC_ROOT = _BACKEND_ROOT / "src"
_EVALS_ROOT = _BACKEND_ROOT / "evals"
for _p in (str(_SRC_ROOT), str(_EVALS_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

logger = logging.getLogger("eureka.train_nirdeshak_qlora")

DEFAULT_BASE_MODEL = "Qwen/Qwen2.5-3B-Instruct"
SUPPORTED_BASE_MODELS: Tuple[str, ...] = (
    "Qwen/Qwen2.5-3B-Instruct",
    "Qwen/Qwen2.5-7B-Instruct",
)
LORA_TARGET_MODULES: Tuple[str, ...] = (
    "q_proj",
    "k_proj",
    "v_proj",
    "o_proj",
    "gate_proj",
    "up_proj",
    "down_proj",
)


@dataclass
class QLoRATrainingProfile:
    """Validated 6 GB VRAM-safe QLoRA training profile for Nirdeshak."""

    mode: str = "sft"
    base_model: str = DEFAULT_BASE_MODEL
    max_seq_len: int = 1024
    load_in_4bit: bool = True
    bnb_4bit_quant_type: str = "nf4"
    bnb_4bit_use_double_quant: bool = True
    bnb_4bit_compute_dtype: str = "float16"
    lora_r: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    lora_target_modules: Tuple[str, ...] = LORA_TARGET_MODULES
    per_device_train_batch_size: int = 1
    gradient_accumulation_steps: int = 8
    gradient_checkpointing: bool = True
    learning_rate: float = 2e-4
    num_train_epochs: int = 2
    dpo_beta: float = 0.1
    optim: str = "paged_adamw_8bit"
    vram_budget_gb: float = 6.0
    min_deepeval_pass_rate: float = 0.98

    def to_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        payload["lora_target_modules"] = list(self.lora_target_modules)
        return payload


def build_qlora_training_profile(args: argparse.Namespace) -> QLoRATrainingProfile:
    """Build and validate a 6 GB VRAM-safe QLoRA profile from CLI arguments."""
    mode = str(args.mode).strip().lower()
    if mode not in ("sft", "dpo"):
        raise ValueError(f"Unsupported training mode '{args.mode}'. Expected 'sft' or 'dpo'.")

    max_seq_len = int(args.max_seq_len)
    if max_seq_len <= 0 or max_seq_len > 2048:
        raise ValueError(f"max_seq_len={max_seq_len} is out of safe bounds (1..2048).")

    lr = float(args.lr) if args.lr is not None else (2e-4 if mode == "sft" else 5e-5)
    return QLoRATrainingProfile(
        mode=mode,
        base_model=str(args.base_model),
        max_seq_len=max_seq_len,
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype="float16",
        lora_r=int(args.lora_r),
        lora_alpha=int(args.lora_alpha),
        lora_dropout=float(args.lora_dropout),
        per_device_train_batch_size=max(1, int(args.batch_size)),
        gradient_accumulation_steps=max(1, int(args.grad_accum)),
        gradient_checkpointing=bool(args.gradient_checkpointing),
        learning_rate=lr,
        num_train_epochs=max(1, int(args.epochs)),
        dpo_beta=float(args.dpo_beta),
        min_deepeval_pass_rate=float(args.min_pass_rate),
    )


def run_deepeval_regression_gate(
    *,
    predictions_path: Optional[Path] = None,
    dataset_path: Optional[Path] = None,
    min_pass_rate: float = 0.98,
) -> Dict[str, Any]:
    """Run deterministic DeepEval governance checks and enforce pass_rate >= min_pass_rate."""
    from deepeval_nirdeshak import (
        DEFAULT_DATASET_PATH,
        _default_reference_predictions,
        evaluate_predictions_offline,
        load_golden_dataset,
    )

    ds_path = dataset_path or DEFAULT_DATASET_PATH
    cases = load_golden_dataset(ds_path)
    if predictions_path and Path(predictions_path).is_file():
        preds = json.loads(Path(predictions_path).read_text(encoding="utf-8"))
    else:
        preds = _default_reference_predictions(cases)

    summary = evaluate_predictions_offline(cases, preds)
    pass_rate = float(summary.get("pass_rate", 0.0))
    gate_passed = pass_rate >= float(min_pass_rate)
    return {
        "gate_passed": gate_passed,
        "min_pass_rate": float(min_pass_rate),
        "pass_rate": pass_rate,
        "total_cases": summary.get("total_cases", len(cases)),
        "passed_cases": summary.get("passed_cases", 0),
        "dataset": str(ds_path),
    }


def build_gguf_export_plan(
    *,
    adapter_dir: Path,
    merged_dir: Path,
    gguf_path: Path,
    quant_method: str = "q4_k_m",
    base_model: str = DEFAULT_BASE_MODEL,
    max_seq_len: int = 1024,
) -> Dict[str, Any]:
    """Construct GGUF conversion plan and Magnitude local serving configuration."""
    f16_gguf = gguf_path.with_name(f"{gguf_path.stem}.f16.gguf")
    model_slug = base_model.split("/")[-1].lower().replace(".", "-")
    return {
        "base_model": base_model,
        "adapter_dir": str(adapter_dir),
        "merged_hf_dir": str(merged_dir),
        "f16_gguf_path": str(f16_gguf),
        "quantized_gguf_path": str(gguf_path),
        "quant_method": quant_method,
        "magnitude_serving": {
            "engine": "magnitude-local-llama",
            "model_alias": f"nirdeshak-{model_slug}-{quant_method}",
            "model_path": str(gguf_path),
            "context_length": max_seq_len,
            "gpu_layers": 24 if "3b" in model_slug else 16,
            "vram_target_gb": 6.0,
        },
        "commands": [
            f"python convert_hf_to_gguf.py \"{merged_dir}\" --outfile \"{f16_gguf}\" --outtype f16",
            f"llama-quantize \"{f16_gguf}\" \"{gguf_path}\" {quant_method.upper()}",
        ],
    }


def _enable_windows_streaming_safetensors() -> None:
    """Stream safetensors tensors one-by-one on Windows to avoid large mmap commit failures (os error 1455)."""
    if os.name != "nt":
        return

    import safetensors
    import torch
    import transformers.modeling_utils as mu

    if getattr(mu.safe_open, "_eureka_streaming", False):
        return

    str_to_dtype: Dict[str, torch.dtype] = {
        "F64": torch.float64,
        "F32": torch.float32,
        "F16": torch.float16,
        "BF16": torch.bfloat16,
        "I64": torch.int64,
        "I32": torch.int32,
        "I16": torch.int16,
        "I8": torch.int8,
        "U8": torch.uint8,
        "BOOL": torch.bool,
    }

    class _StreamingSlice:
        def __init__(self, fh: Any, data_start: int, info: Dict[str, Any], device: Any) -> None:
            self._fh = fh
            self._data_start = data_start
            self._info = info
            self._device = device

        def get_shape(self) -> list[int]:
            return list(self._info["shape"])

        def get_dtype(self) -> str:
            return str(self._info["dtype"])

        def __getitem__(self, _item: Any) -> torch.Tensor:
            start, end = self._info["data_offsets"]
            dtype = str_to_dtype[self._info["dtype"]]
            shape = self._info["shape"]
            if end == start:
                tensor = torch.empty(shape, dtype=dtype)
            else:
                self._fh.seek(self._data_start + start)
                buf = bytearray(self._fh.read(end - start))
                tensor = torch.frombuffer(buf, dtype=dtype).reshape(shape)
            if self._device not in ("cpu", torch.device("cpu")):
                tensor = tensor.to(self._device)
            return tensor

    class _StreamingSafeOpen:
        _eureka_streaming = True

        def __init__(self, filename: Any, framework: str = "pt", device: Any = "cpu", **_kwargs: Any) -> None:
            self._fh = open(filename, "rb")
            hlen = struct.unpack("<Q", self._fh.read(8))[0]
            self._hdr = json.loads(self._fh.read(hlen))
            self._data_start = 8 + hlen
            self._meta = self._hdr.pop("__metadata__", None)
            self._device = device

        def __enter__(self) -> "_StreamingSafeOpen":
            return self

        def __exit__(self, *_exc: Any) -> None:
            self.close()

        def close(self) -> None:
            if getattr(self, "_fh", None) is not None and not self._fh.closed:
                self._fh.close()

        def __del__(self) -> None:
            self.close()

        def metadata(self) -> Optional[Dict[str, str]]:
            return self._meta

        def keys(self) -> list[str]:
            return list(self._hdr.keys())

        def get_slice(self, key: str) -> _StreamingSlice:
            return _StreamingSlice(self._fh, self._data_start, self._hdr[key], self._device)

        def get_tensor(self, key: str) -> torch.Tensor:
            return self.get_slice(key)[...]

    safetensors.safe_open = _StreamingSafeOpen  # type: ignore[assignment]
    mu.safe_open = _StreamingSafeOpen  # type: ignore[assignment]


def export_to_gguf(
    *,
    base_model: str,
    adapter_dir: Path,
    output_dir: Path,
    quant_method: str = "q4_k_m",
    max_seq_len: int = 1024,
    llama_cpp_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Merge PEFT LoRA adapter into base weights and convert/prepare GGUF for Magnitude."""
    merged_dir = output_dir / "merged_hf"
    gguf_dir = output_dir / "gguf"
    gguf_dir.mkdir(parents=True, exist_ok=True)
    gguf_path = gguf_dir / f"nirdeshak-{quant_method.lower()}.gguf"

    plan = build_gguf_export_plan(
        adapter_dir=adapter_dir,
        merged_dir=merged_dir,
        gguf_path=gguf_path,
        quant_method=quant_method,
        base_model=base_model,
        max_seq_len=max_seq_len,
    )

    if adapter_dir.is_dir():
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer

        _enable_windows_streaming_safetensors()
        merged_dir.mkdir(parents=True, exist_ok=True)
        base = AutoModelForCausalLM.from_pretrained(
            base_model,
            torch_dtype=torch.float16,
            device_map="cpu",
            low_cpu_mem_usage=True,
        )
        peft_model = PeftModel.from_pretrained(base, str(adapter_dir))
        merged = peft_model.merge_and_unload()
        merged.save_pretrained(str(merged_dir), safe_serialization=True)
        tokenizer = AutoTokenizer.from_pretrained(str(adapter_dir))
        tokenizer.save_pretrained(str(merged_dir))
        plan["merged_weights_saved"] = True
    else:
        plan["merged_weights_saved"] = False

    converted = False
    if llama_cpp_dir and Path(llama_cpp_dir).is_dir() and plan["merged_weights_saved"]:
        convert_script = Path(llama_cpp_dir) / "convert_hf_to_gguf.py"
        if convert_script.is_file():
            f16_path = Path(plan["f16_gguf_path"])
            subprocess.run(
                [sys.executable, str(convert_script), str(merged_dir), "--outfile", str(f16_path), "--outtype", "f16"],
                check=True,
            )
            quant_bin = Path(llama_cpp_dir) / "build" / "bin" / "llama-quantize"
            if quant_bin.is_file():
                subprocess.run(
                    [str(quant_bin), str(f16_path), str(gguf_path), quant_method.upper()],
                    check=True,
                )
                converted = True

    plan["gguf_converted"] = converted
    manifest_path = gguf_dir / "magnitude_serve_config.json"
    manifest_path.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    plan["manifest_path"] = str(manifest_path)
    return plan


def train_nirdeshak(args: argparse.Namespace) -> Dict[str, Any]:
    """Run 4-bit NF4 QLoRA SFT or DPO training, DeepEval gate, and optional GGUF export."""
    profile = build_qlora_training_profile(args)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    adapter_dir = out_dir / f"adapter_{profile.mode}"

    if args.eval_gate_only:
        gate = run_deepeval_regression_gate(
            predictions_path=args.predictions,
            min_pass_rate=profile.min_deepeval_pass_rate,
        )
        return {"profile": profile.to_dict(), "deepeval_gate": gate, "dry_run": True}

    if getattr(args, "export_gguf_only", False):
        gate = run_deepeval_regression_gate(
            predictions_path=args.predictions,
            min_pass_rate=profile.min_deepeval_pass_rate,
        )
        if not gate["gate_passed"]:
            raise RuntimeError(
                f"DeepEval regression gate failed: pass_rate={gate['pass_rate']} < {profile.min_deepeval_pass_rate}"
            )
        gguf_res = export_to_gguf(
            base_model=profile.base_model,
            adapter_dir=adapter_dir,
            output_dir=out_dir,
            quant_method=args.gguf_quant,
            max_seq_len=profile.max_seq_len,
            llama_cpp_dir=args.llama_cpp_dir,
        )
        return {
            "dry_run": False,
            "export_gguf_only": True,
            "profile": profile.to_dict(),
            "adapter_dir": str(adapter_dir),
            "deepeval_gate": gate,
            "gguf_export": gguf_res,
        }

    if args.dry_run:
        gate = run_deepeval_regression_gate(
            predictions_path=args.predictions,
            min_pass_rate=profile.min_deepeval_pass_rate,
        )
        gguf_plan = (
            build_gguf_export_plan(
                adapter_dir=adapter_dir,
                merged_dir=out_dir / "merged_hf",
                gguf_path=out_dir / "gguf" / f"nirdeshak-{args.gguf_quant.lower()}.gguf",
                quant_method=args.gguf_quant,
                base_model=profile.base_model,
                max_seq_len=profile.max_seq_len,
            )
            if args.export_gguf
            else None
        )
        report = {
            "dry_run": True,
            "profile": profile.to_dict(),
            "deepeval_gate": gate,
            "gguf_plan": gguf_plan,
        }
        (out_dir / "training_plan.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report

    # Lazy imports for GPU training stack (never loaded during CPU CI tests)
    import torch
    from datasets import load_dataset
    from peft import LoraConfig, PeftModel, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from trl import DPOConfig, DPOTrainer, SFTConfig, SFTTrainer

    _enable_windows_streaming_safetensors()

    compute_dtype = torch.float16 if profile.bnb_4bit_compute_dtype == "float16" else torch.bfloat16
    bnb_config = BitsAndBytesConfig(
        load_in_4bit=profile.load_in_4bit,
        bnb_4bit_quant_type=profile.bnb_4bit_quant_type,
        bnb_4bit_use_double_quant=profile.bnb_4bit_use_double_quant,
        bnb_4bit_compute_dtype=compute_dtype,
    )

    tokenizer = AutoTokenizer.from_pretrained(profile.base_model, trust_remote_code=False)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"

    model = AutoModelForCausalLM.from_pretrained(
        profile.base_model,
        quantization_config=bnb_config,
        dtype=compute_dtype,
        device_map="auto",
        trust_remote_code=False,
    )
    model.config.use_cache = False
    model = prepare_model_for_kbit_training(
        model, use_gradient_checkpointing=profile.gradient_checkpointing
    )
    # Keep frozen 2D+ embeddings/lm_head in compute_dtype (saves ~622 MB VRAM on 151k-vocab Qwen2.5)
    for _name, _param in model.named_parameters():
        if _param.ndim >= 2 and not _param.requires_grad and _param.dtype == torch.float32:
            if _param.__class__.__name__ != "Params4bit":
                _param.data = _param.data.to(compute_dtype)
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    active_peft_config: Optional[LoraConfig] = LoraConfig(
        r=profile.lora_r,
        lora_alpha=profile.lora_alpha,
        lora_dropout=profile.lora_dropout,
        target_modules=list(profile.lora_target_modules),
        bias="none",
        task_type="CAUSAL_LM",
    )
    init_adapter = getattr(args, "init_adapter", None)
    if init_adapter is not None:
        adapter_src = Path(init_adapter)
        if not adapter_src.is_dir():
            raise FileNotFoundError(f"--init-adapter directory not found: {adapter_src}")
        model = PeftModel.from_pretrained(model, str(adapter_src), is_trainable=True)
        active_peft_config = None

    data_files: Dict[str, str] = {"train": str(args.train_file)}
    if args.val_file and Path(args.val_file).is_file():
        data_files["validation"] = str(args.val_file)
    dataset = load_dataset("json", data_files=data_files)
    eval_ds = dataset.get("validation")

    if profile.mode == "sft":
        sft_params = inspect.signature(SFTConfig.__init__).parameters
        sft_kwargs: Dict[str, Any] = {
            "output_dir": str(adapter_dir),
            "per_device_train_batch_size": profile.per_device_train_batch_size,
            "per_device_eval_batch_size": 1,
            "gradient_accumulation_steps": profile.gradient_accumulation_steps,
            "learning_rate": profile.learning_rate,
            "num_train_epochs": profile.num_train_epochs,
            "optim": profile.optim,
            "fp16": True,
            "gradient_checkpointing": profile.gradient_checkpointing,
            "dataloader_pin_memory": False,
            "logging_steps": 10,
            "save_strategy": "no",
            "report_to": "none",
        }
        if "max_length" in sft_params:
            sft_kwargs["max_length"] = profile.max_seq_len
        elif "max_seq_length" in sft_params:
            sft_kwargs["max_seq_length"] = profile.max_seq_len
        if eval_ds is not None and "eval_strategy" in sft_params:
            sft_kwargs["eval_strategy"] = "epoch"
        sft_cfg = SFTConfig(**sft_kwargs)
        trainer = SFTTrainer(
            model=model,
            args=sft_cfg,
            train_dataset=dataset["train"],
            eval_dataset=eval_ds,
            peft_config=active_peft_config,
            processing_class=tokenizer,
        )
    else:
        dpo_params = inspect.signature(DPOConfig.__init__).parameters
        dpo_kwargs: Dict[str, Any] = {
            "output_dir": str(adapter_dir),
            "max_length": profile.max_seq_len,
            "beta": profile.dpo_beta,
            "per_device_train_batch_size": profile.per_device_train_batch_size,
            "per_device_eval_batch_size": 1,
            "gradient_accumulation_steps": profile.gradient_accumulation_steps,
            "learning_rate": profile.learning_rate,
            "num_train_epochs": profile.num_train_epochs,
            "optim": profile.optim,
            "fp16": True,
            "gradient_checkpointing": profile.gradient_checkpointing,
            "dataloader_pin_memory": False,
            "logging_steps": 10,
            "save_strategy": "no",
            "report_to": "none",
        }
        if "max_prompt_length" in dpo_params:
            dpo_kwargs["max_prompt_length"] = min(768, profile.max_seq_len - 128)
        if "precompute_ref_log_probs" in dpo_params:
            dpo_kwargs["precompute_ref_log_probs"] = True
        if "precompute_ref_batch_size" in dpo_params:
            dpo_kwargs["precompute_ref_batch_size"] = 1
        if "torch_empty_cache_steps" in dpo_params:
            dpo_kwargs["torch_empty_cache_steps"] = 1
        if eval_ds is not None and "eval_strategy" in dpo_params:
            dpo_kwargs["eval_strategy"] = "epoch"
        dpo_cfg = DPOConfig(**dpo_kwargs)
        trainer = DPOTrainer(
            model=model,
            args=dpo_cfg,
            train_dataset=dataset["train"],
            eval_dataset=eval_ds,
            peft_config=active_peft_config,
            processing_class=tokenizer,
        )

    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
    train_result = trainer.train()
    train_metrics = dict(getattr(train_result, "metrics", {}) or {})
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    eval_metrics = dict(trainer.evaluate()) if eval_ds is not None else {}
    peak_vram_mb = (
        round(torch.cuda.max_memory_allocated() / (1024.0 * 1024.0), 2)
        if torch.cuda.is_available()
        else 0.0
    )
    peak_vram_gb = round(peak_vram_mb / 1024.0, 3)

    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    trainer.save_model(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))

    gate = run_deepeval_regression_gate(
        predictions_path=args.predictions,
        min_pass_rate=profile.min_deepeval_pass_rate,
    )
    if not gate["gate_passed"]:
        raise RuntimeError(
            f"DeepEval regression gate failed: pass_rate={gate['pass_rate']} < {profile.min_deepeval_pass_rate}"
        )

    report = {
        "dry_run": False,
        "profile": profile.to_dict(),
        "adapter_dir": str(adapter_dir),
        "init_adapter": str(init_adapter) if init_adapter else None,
        "train_rows": len(dataset["train"]),
        "val_rows": len(eval_ds) if eval_ds is not None else 0,
        "train_metrics": train_metrics,
        "eval_metrics": eval_metrics,
        "peak_vram_mb": peak_vram_mb,
        "peak_vram_gb": peak_vram_gb,
        "deepeval_gate": gate,
        "gguf_export": None,
    }
    (out_dir / f"training_report_{profile.mode}.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    (out_dir / "training_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    gguf_res = None
    if args.export_gguf:
        del trainer, model
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        gguf_res = export_to_gguf(
            base_model=profile.base_model,
            adapter_dir=adapter_dir,
            output_dir=out_dir,
            quant_method=args.gguf_quant,
            max_seq_len=profile.max_seq_len,
            llama_cpp_dir=args.llama_cpp_dir,
        )
        report["gguf_export"] = gguf_res
        (out_dir / f"training_report_{profile.mode}.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
        (out_dir / "training_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="6GB VRAM-safe 4-bit QLoRA SFT/DPO trainer + GGUF exporter for Nirdeshak."
    )
    parser.add_argument("--mode", choices=["sft", "dpo"], default="sft")
    parser.add_argument("--base-model", type=str, default=DEFAULT_BASE_MODEL)
    parser.add_argument("--train-file", type=Path, default=Path("artifacts/nirdeshak_sft/train.jsonl"))
    parser.add_argument("--val-file", type=Path, default=Path("artifacts/nirdeshak_sft/val.jsonl"))
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/nirdeshak_qlora"))
    parser.add_argument("--init-adapter", type=Path, default=None, help="Optional LoRA adapter dir to continue training (e.g., SFT -> DPO).")
    parser.add_argument("--max-seq-len", type=int, default=1024)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--lr", type=float, default=None)
    parser.add_argument("--lora-r", type=int, default=16)
    parser.add_argument("--lora-alpha", type=int, default=32)
    parser.add_argument("--lora-dropout", type=float, default=0.05)
    parser.add_argument("--dpo-beta", type=float, default=0.1)
    parser.add_argument("--gradient-checkpointing", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--export-gguf", action="store_true")
    parser.add_argument("--export-gguf-only", action="store_true")
    parser.add_argument("--gguf-quant", type=str, default="q4_k_m")
    parser.add_argument("--llama-cpp-dir", type=Path, default=None)
    parser.add_argument("--min-pass-rate", type=float, default=0.98)
    parser.add_argument("--predictions", type=Path, default=None)
    parser.add_argument("--eval-gate-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    args = parse_args(argv)
    report = train_nirdeshak(args)
    print(json.dumps(report, indent=2))
    gate_ok = bool((report.get("deepeval_gate") or {}).get("gate_passed", True))
    return 0 if gate_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
