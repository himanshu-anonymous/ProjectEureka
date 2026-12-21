"""Unit tests for self-hosted CPU ONNX MuRIL, local E5 embedder, and Celery ml_inference routing."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from eureka.copilot.config import CopilotSettings
from eureka.core.celery_app import celery_app
from eureka.processor.onnx_muril import OnnxMurilSentimentEngine
from eureka.processor.onnx_runtime import clear_session_cache


class _FakeEncoded:
    def __init__(self, length: int = 4):
        self.ids = [101] + [200] * (length - 1)
        self.attention_mask = [1, 1, 1, 0] if length >= 4 else [1] * length
        self.type_ids = [0] * length


class _FakeTokenizer:
    def __init__(self):
        self.batched_inputs = []

    def encode_batch(self, texts):
        self.batched_inputs.append(list(texts))
        return [_FakeEncoded(4) for _ in texts]


class _FakeInput:
    def __init__(self, name: str):
        self.name = name


def _create_dummy_bundle(root, model_filename="model.onnx", manifest=None):
    root.mkdir(parents=True, exist_ok=True)
    (root / model_filename).write_bytes(b"fake-onnx")
    (root / "tokenizer.json").write_text("{}", encoding="utf-8")
    if manifest is not None:
        (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_onnx_muril_softmax_batching_and_lazy_cache(tmp_path, monkeypatch):
    clear_session_cache()
    bundle_dir = tmp_path / "muril"
    _create_dummy_bundle(
        bundle_dir,
        manifest={
            "model": "muril-onnx-int8",
            "model_file": "model.onnx",
            "tokenizer_file": "tokenizer.json",
            "id2label": {"0": "negative", "1": "neutral", "2": "positive"},
        },
    )

    session_calls = []

    class FakeSession:
        def get_inputs(self):
            return [_FakeInput("input_ids"), _FakeInput("attention_mask"), _FakeInput("token_type_ids")]

        def run(self, _outputs, feed):
            batch_size = feed["input_ids"].shape[0]
            assert feed["token_type_ids"].shape == feed["input_ids"].shape
            logits = np.array([[0.2, 0.4, 3.0], [3.5, 0.1, -0.5]], dtype=np.float32)
            return [logits[:batch_size]]

    fake_session = FakeSession()
    fake_tok = _FakeTokenizer()

    monkeypatch.setattr(
        "eureka.processor.onnx_muril.create_cpu_session",
        lambda path, intra_op_num_threads=None: session_calls.append((path, intra_op_num_threads)) or fake_session,
    )
    monkeypatch.setattr("eureka.processor.onnx_muril.load_hf_tokenizer", lambda *_a, **_kw: fake_tok)

    engine = OnnxMurilSentimentEngine(model_dir=bundle_dir, intra_op_num_threads=4)
    batch = engine.analyze_batch(
        ["विकास कार्य यशस्वी झाले", "नागरिकांचा तीव्र निषेध"],
        lang="mr",
    )
    assert len(batch) == 2
    assert batch[0]["label"] == "positive"
    assert batch[0]["model"] == "muril-onnx-int8"
    assert batch[0]["provenance"] == "local_onnx"
    assert pytest.approx(sum(batch[0]["scores"].values()), rel=1e-3) == 1.0
    assert batch[0]["polarity_score"] > 0.5

    assert batch[1]["label"] == "negative"
    assert batch[1]["polarity_score"] < -0.5

    single = engine.analyze("अधिकृत माहिती", lang="hi")
    assert single["label"] == "positive"
    assert len(session_calls) == 1
    assert session_calls[0][1] == 4


def test_onnx_muril_fails_closed_when_model_missing(tmp_path, monkeypatch):
    from eureka.processor import muril_tasks

    OnnxMurilSentimentEngine.reset_instance()
    missing_dir = tmp_path / "does-not-exist"
    monkeypatch.setenv("MURIL_ONNX_ENABLED", "true")
    monkeypatch.setenv("MURIL_MODEL_DIR", str(missing_dir))

    with pytest.raises(FileNotFoundError, match="MuRIL ONNX model directory"):
        OnnxMurilSentimentEngine(model_dir=missing_dir).analyze("test")

    event_id = str(uuid.uuid4())
    canonical = SimpleNamespace(
        id=uuid.UUID(event_id),
        title="Test",
        summary="मराठी बातमी",
        primary_language="mr",
        sentiment_label=None,
        sentiment_score=None,
        last_updated_at=datetime.now(timezone.utc),
        status="pending_review",
    )

    class FakeSession:
        def get(self, _model, _uid):
            return canonical

    @contextmanager
    def fake_ctx():
        yield FakeSession()

    monkeypatch.setattr(muril_tasks, "sync_db_context", fake_ctx)
    result = muril_tasks.process_muril_sentiment_task(event_id)
    assert result["status"] == "error"
    assert result["error"] == "MURIL_MODEL_MISSING"
    assert result["provenance"] == "local_onnx"
    assert canonical.sentiment_label is None


def test_local_onnx_embedder_e5_prefixes_mean_pool_l2_and_evidence_index(tmp_path, monkeypatch):
    from eureka.copilot import evidence_index
    from eureka.copilot.local_embedder import LocalOnnxEmbedder

    LocalOnnxEmbedder.reset_instance()
    emb_dir = tmp_path / "embeddings"
    _create_dummy_bundle(
        emb_dir,
        manifest={
            "model_id": "intfloat/multilingual-e5-base",
            "model_file": "model.onnx",
            "tokenizer_file": "tokenizer.json",
            "dimension": 768,
        },
    )

    fake_tok = _FakeTokenizer()

    class FakeEmbedSession:
        def get_inputs(self):
            return [_FakeInput("input_ids"), _FakeInput("attention_mask")]

        def run(self, _outputs, feed):
            batch, seq = feed["input_ids"].shape
            hidden = np.zeros((batch, seq, 768), dtype=np.float32)
            # Active tokens have deterministic positive signal; masked padding token (idx 3) has extreme noise
            # to verify attention_mask zeros out padding before mean pooling.
            hidden[:, :3, :4] = np.array([1.0, 2.0, 3.0, 4.0], dtype=np.float32)
            hidden[:, 3, :] = 9999.0
            return [hidden]

    monkeypatch.setattr("eureka.copilot.local_embedder.create_cpu_session", lambda _p, intra_op_num_threads=None: FakeEmbedSession())
    monkeypatch.setattr("eureka.copilot.local_embedder.load_hf_tokenizer", lambda *_a, **_kw: fake_tok)

    embedder = LocalOnnxEmbedder(model_dir=emb_dir)
    passage_vecs = embedder.embed_passages(["Beed crop insurance verified", "passage: Already prefixed"])
    assert fake_tok.batched_inputs[-1] == [
        "passage: Beed crop insurance verified",
        "passage: Already prefixed",
    ]
    assert len(passage_vecs) == 2
    assert len(passage_vecs[0]) == 768
    assert pytest.approx(np.linalg.norm(passage_vecs[0]), rel=1e-5) == 1.0
    # Unmasked padding exclusion means dimensions 4..767 must remain 0.0
    assert all(v == 0.0 for v in passage_vecs[0][4:])

    settings = CopilotSettings(
        COPILOT_EVIDENCE_INDEX_ENABLED=True,
        COPILOT_EMBEDDER_BACKEND="local_onnx",
        EMBEDDINGS_MODEL_DIR=str(emb_dir),
        QDRANT_URL="http://qdrant.local",
        THESYS_API_KEY=None,
    )
    monkeypatch.setattr(evidence_index, "get_copilot_settings", lambda: settings)

    captured_dims = []
    search_requests = []

    class FakeResp:
        def __init__(self, status_code=200, payload=None):
            self.status_code = status_code
            self._payload = payload or {"result": []}

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class FakeHttpxClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def get(self, _url, **_kwargs):
            return FakeResp(200, {"result": {"config": {"params": {"vectors": {"size": 768}}}}})

        def post(self, url, **kwargs):
            search_requests.append((url, kwargs.get("json")))
            return FakeResp(200, {"result": []})

    monkeypatch.setattr(evidence_index.httpx, "Client", FakeHttpxClient)
    monkeypatch.setattr(
        evidence_index,
        "_ensure_collection",
        lambda dim: captured_dims.append(dim),
    )

    evidence_index.search_verified_evidence("crop insurance status", ["MH-20"], 5)
    assert fake_tok.batched_inputs[-1] == ["query: crop insurance status"]
    assert captured_dims == [768]
    assert len(search_requests[0][1]["vector"]) == 768
    LocalOnnxEmbedder.reset_instance()


def test_celery_ml_inference_routing_and_cli_parser():
    import sys
    from pathlib import Path

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from prepare_onnx_models import parse_args

    queue_names = {q.name for q in celery_app.conf.task_queues}
    assert "ml_inference" in queue_names
    assert "processor" in queue_names

    routes = celery_app.conf.task_routes
    assert routes["eureka.processor.muril_tasks.*"]["queue"] == "ml_inference"
    assert routes["eureka.processor.onnx_runtime.*"]["queue"] == "ml_inference"
    assert routes["eureka.copilot.evidence_index.*"]["queue"] == "ml_inference"
    assert routes["eureka.scoring.scoring_tasks.*"]["queue"] == "processor"

    args = parse_args(["--target-dir", "/tmp/models", "--models", "muril,embeddings", "--export-stgnn", "--sentiment-model", "cardiffnlp/twitter-xlm-roberta-base-sentiment"])
    assert str(args.target_dir).endswith("models")
    assert args.export_stgnn is True
    assert args.muril_model_id == "cardiffnlp/twitter-xlm-roberta-base-sentiment"


def test_onnx_sentiment_xlmr_without_token_type_ids_and_multilingual_lang_detection(tmp_path, monkeypatch):
    clear_session_cache()
    bundle_dir = tmp_path / "xlmr"
    _create_dummy_bundle(
        bundle_dir,
        manifest={
            "model": "xlm-roberta-sentiment-onnx-int8",
            "model_id": "cardiffnlp/twitter-xlm-roberta-base-sentiment",
            "model_file": "model.onnx",
            "tokenizer_file": "tokenizer.json",
            "pad_token": "<pad>",
            "pad_id": 1,
            "id2label": {"0": "negative", "1": "neutral", "2": "positive"},
        },
    )

    seen_feeds = []
    seen_loader_kwargs = []

    class XlmrFakeSession:
        def get_inputs(self):
            return [_FakeInput("input_ids"), _FakeInput("attention_mask")]

        def run(self, _outputs, feed):
            seen_feeds.append(dict(feed))
            assert "token_type_ids" not in feed
            logits = np.array(
                [
                    [-1.0, 0.2, 3.2],   # positive (mr)
                    [3.1, 0.1, -0.8],   # negative (hi)
                    [-0.5, 2.8, -0.4],  # neutral (en)
                ],
                dtype=np.float32,
            )
            return [logits[: feed["input_ids"].shape[0]]]

    fake_tok = _FakeTokenizer()
    monkeypatch.setattr(
        "eureka.processor.onnx_muril.create_cpu_session",
        lambda _p, intra_op_num_threads=None: XlmrFakeSession(),
    )
    monkeypatch.setattr(
        "eureka.processor.onnx_muril.load_hf_tokenizer",
        lambda _p, **kwargs: seen_loader_kwargs.append(kwargs) or fake_tok,
    )

    engine = OnnxMurilSentimentEngine(model_dir=bundle_dir, intra_op_num_threads=4)
    results = engine.analyze_batch(
        [
            "महाराष्ट्र शासन विकास कामे यशस्वीपणे पूर्ण झाली आहेत.",
            "किसानों के लिए राहत राशि नहीं पहुंची और नुकसान हुआ है।",
            "District collectorate issued routine water supply briefing.",
        ]
    )
    assert seen_loader_kwargs[0]["pad_id"] == 1
    assert seen_loader_kwargs[0]["pad_token"] == "<pad>"
    assert len(seen_feeds) == 1

    assert [r["language"] for r in results] == ["mr", "hi", "en"]
    assert [r["label"] for r in results] == ["positive", "negative", "neutral"]
    assert all(r["model"] == "xlm-roberta-sentiment-onnx-int8" for r in results)
    assert all(r["provenance"] == "local_onnx" for r in results)


def test_load_hf_tokenizer_supports_v1_compile_api(tmp_path, monkeypatch):
    import sys
    import types
    from eureka.processor.onnx_runtime import load_hf_tokenizer

    tok_file = tmp_path / "tokenizer.json"
    tok_file.write_text("{}", encoding="utf-8")

    class FakeCompiled:
        def encode_batch(self, texts):
            return [_FakeEncoded(4) for _ in texts]

    class FakeV1Tokenizer:
        def __init__(self):
            self.truncation = None
            self.padding = None

        @classmethod
        def from_file(cls, _path):
            return cls()

        def compile(self):
            return FakeCompiled()

    fake_mod = types.ModuleType("tokenizers")
    fake_mod.Tokenizer = FakeV1Tokenizer
    fake_mod.Truncation = lambda max_length: ("trunc", max_length)
    fake_mod.Padding = lambda pad_id, pad_token: ("pad", pad_id, pad_token)
    monkeypatch.setitem(sys.modules, "tokenizers", fake_mod)

    compiled = load_hf_tokenizer(tok_file, max_length=256, pad_id=0, pad_token="[PAD]")
    assert isinstance(compiled, FakeCompiled)
    assert len(compiled.encode_batch(["test"])) == 1
