"""Indexing many texts must not hold them all in the model at once."""

from types import SimpleNamespace

import numpy as np

from eureka.copilot.local_embedder import EMBED_BATCH_SIZE, LocalOnnxEmbedder


def test_texts_are_embedded_in_small_ordered_batches(monkeypatch):
    sizes = []

    class Session:
        def get_inputs(self):
            return [SimpleNamespace(name="input_ids"), SimpleNamespace(name="attention_mask")]

        def run(self, _outputs, feed):
            sizes.append(len(feed["input_ids"]))
            return [np.stack([np.array([1.0, row[0]], dtype=np.float32) for row in feed["input_ids"]])]

    embedder = object.__new__(LocalOnnxEmbedder)
    embedder.dimension = 2
    embedder._session = Session()
    embedder._tokenizer = SimpleNamespace(encode_batch=lambda texts: [
        SimpleNamespace(ids=[int(text.split()[-1])], attention_mask=[1]) for text in texts
    ])
    monkeypatch.setattr(embedder, "_ensure_loaded", lambda: None)

    vectors = embedder.embed_many([str(number) for number in range(20)])

    assert max(sizes) <= EMBED_BATCH_SIZE and sum(sizes) == 20
    assert [round(second / first) for first, second in vectors] == list(range(20))
