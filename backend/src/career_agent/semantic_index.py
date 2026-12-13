"""Offline retrieval of candidate meanings. The index contains questions, never answers."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from threading import Lock

from .application_judgment import normalize

MODEL = Path(__file__).with_name('minilm')
WEIGHTS = 'model_quint8_avx2.onnx'
DIGESTS = {
    WEIGHTS: 'b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21',
    'tokenizer.json': 'be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037',
}


class Encoder:
    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        for name, expected in DIGESTS.items():
            with (MODEL / name).open('rb') as f:
                if hashlib.file_digest(f, 'sha256').hexdigest() != expected:
                    raise ValueError('Unexpected sentence encoder digest')
        options = ort.SessionOptions()
        options.inter_op_num_threads = options.intra_op_num_threads = 1
        options.use_deterministic_compute = True
        self.model = ort.InferenceSession(str(MODEL / WEIGHTS), options, providers=['CPUExecutionProvider'])
        self.tokenizer = Tokenizer.from_file(str(MODEL / 'tokenizer.json'))
        self.tokenizer.no_padding()
        self.tokenizer.no_truncation()

    def embed(self, text):
        import numpy as np

        ids = np.array([self.tokenizer.encode(text).ids], dtype=np.int64)
        if ids.size > 128:
            return None
        hidden, = self.model.run(None, dict(input_ids=ids, attention_mask=np.ones_like(ids),
                                            token_type_ids=np.zeros_like(ids)))
        sentence = hidden[0].mean(axis=0)
        return sentence / np.linalg.norm(sentence)


class FamilyIndex:
    def __init__(self):
        import numpy as np

        self.encoder = Encoder()
        samples = json.loads((MODEL / 'families.json').read_text())
        self.names = [name for name, examples in samples.items() for _ in examples]
        self.matrix = np.stack([self.encoder.embed(q) for examples in samples.values() for q in examples])

    def rank(self, text):
        import numpy as np

        vector = self.encoder.embed(text)
        if vector is None:
            return ()
        scores = np.einsum('ij,j->i', self.matrix, vector)
        best = {}
        for name, score in zip(self.names, scores, strict=True):
            best[name] = max(best.get(name, 0.), float(score))
        return tuple(sorted(best.items(), key=lambda pair: -pair[1]))


_init = Lock()
_index = None


@lru_cache(maxsize=4096)
def _rank(text):
    global _index
    if _index is None:
        with _init:
            if _index is None:
                _index = FamilyIndex()
    return _index.rank(text)


def neighbors(label):
    text = normalize(label).rstrip(' ?.:')
    return _rank(text) if text and len(text) <= 500 else ()
