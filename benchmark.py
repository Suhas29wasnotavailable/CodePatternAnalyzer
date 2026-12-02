"""Which representation of code identifies its author best? Measured, with uncertainty.

Five models on the same 50 files (5 authors x 10), each fitted only on training folds:

A. **Current model**: 6 AST counts + the 200 most frequent character 2-4-grams, MLP (128, 64).
B. **Character n-gram TF-IDF + logistic regression**: the classic strong baseline of stylometry
   (Kešelj et al., 2003; Frantzeskou et al., 2007 for source code), with every n-gram 1-4 rather than
   the top 200.
C. **Layout and naming style**: 24 hand-written features of how code *looks*: indentation width,
   blank-line and comment density, line-length profile, quote style, snake_case vs camelCase,
   spacing around operators, use of type hints, f-strings and comprehensions.
D. **Pretrained code embeddings**: jina-embeddings-v2-base-code (a 161M-parameter code encoder,
   8,192-token context), mean-pooled, then logistic regression. Embeddings are trained to capture what
   code *does*; whether they also capture who wrote it is the question.
E. **Ensemble**: the average of B, C and D's probabilities.

Protocol: stratified 5-fold cross-validation repeated 10 times with different shuffles (50 fits per
model), reported as mean accuracy with a 95% interval across repeats. With 50 files a single 5-fold
split moves by several points from the shuffle alone, which is why one split is not enough. The best
model also gets a **label-permutation test**: refit on shuffled authors 200 times, and report how
often chance does as well.

**Open set.** A real attribution system meets code by people it was never trained on. Each author is
held out in turn; the model is trained on the other four, and its top probability is used to decide
"known author or not". Reported as AUROC: 0.5 is guessing, 1.0 is perfect rejection.

Run: ``python benchmark.py``. Writes ``results/benchmark.md``.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import CountVectorizer, TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, roc_auc_score
from sklearn.model_selection import StratifiedKFold
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
EMBED_MODEL = "jinaai/jina-embeddings-v2-base-code"
REPEATS = 10
FOLDS = 5
SEED = 42


# ----------------------------------------------------------------------------- data

def load() -> tuple[list[str], np.ndarray]:
    texts, labels = [], []
    for author in sorted(p for p in (ROOT / "data").iterdir() if p.is_dir()):
        for file in sorted(author.glob("*.py")):
            texts.append(file.read_text(encoding="utf-8", errors="replace"))
            labels.append(author.name)
    return texts, np.array(labels)


# ----------------------------------------------------------------------------- features

def structural(code: str) -> np.ndarray:
    """main.py's six AST features."""
    import ast
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return np.zeros(6)
    funcs = loops = ifs = depth = 0
    stack = [(tree, 0)]
    while stack:
        node, d = stack.pop()
        depth = max(depth, d)
        funcs += isinstance(node, ast.FunctionDef)
        loops += isinstance(node, (ast.For, ast.While))
        ifs += isinstance(node, ast.If)
        stack.extend((child, d + 1) for child in ast.iter_child_nodes(node))
    return np.array([len(code.split("\n")), funcs, loops, ifs, depth, loops + ifs + 1], dtype=float)


from stylometry import style  # noqa: E402


# ----------------------------------------------------------------------------- models

class Model:
    """fit(texts, y) / proba(texts) -> (n, classes) in ``self.classes`` order."""

    def __init__(self, embeddings: dict[str, np.ndarray] | None = None) -> None:
        self.embeddings = embeddings


class CurrentMLP(Model):
    name = "A. Current: AST counts + top-200 char n-grams, MLP"

    def fit(self, texts, y):
        self.vec = CountVectorizer(analyzer="char", ngram_range=(2, 4), max_features=200).fit(texts)
        self.clf = MLPClassifier(hidden_layer_sizes=(128, 64), max_iter=500, random_state=SEED)
        self.clf.fit(self._x(texts), y)
        self.classes = self.clf.classes_
        return self

    def _x(self, texts):
        return np.hstack([np.array([structural(t) for t in texts]),
                          self.vec.transform(texts).toarray()])

    def proba(self, texts):
        return self.clf.predict_proba(self._x(texts))


class CharTfidf(Model):
    name = "B. Char 1-4-gram TF-IDF, logistic regression"

    def fit(self, texts, y):
        self.pipe = make_pipeline(
            TfidfVectorizer(analyzer="char", ngram_range=(1, 4), sublinear_tf=True, min_df=2),
            LogisticRegression(C=10.0, max_iter=5000),
        ).fit(texts, y)
        self.classes = self.pipe.classes_
        return self

    def proba(self, texts):
        return self.pipe.predict_proba(texts)


class Style(Model):
    name = "C. Layout and naming style (24 features), logistic regression"

    def fit(self, texts, y):
        self.pipe = make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=5000))
        self.pipe.fit(np.array([style(t) for t in texts]), y)
        self.classes = self.pipe.classes_
        return self

    def proba(self, texts):
        return self.pipe.predict_proba(np.array([style(t) for t in texts]))


class Embeddings(Model):
    name = "D. Pretrained code embeddings (jina-v2-base-code), logistic regression"

    def _x(self, texts):
        return np.array([self.embeddings[t] for t in texts])

    def fit(self, texts, y):
        self.pipe = make_pipeline(StandardScaler(), LogisticRegression(C=0.5, max_iter=5000))
        self.pipe.fit(self._x(texts), y)
        self.classes = self.pipe.classes_
        return self

    def proba(self, texts):
        return self.pipe.predict_proba(self._x(texts))


class Ensemble(Model):
    name = "E. Ensemble of B, C and D (mean probability)"

    def fit(self, texts, y):
        self.parts = [CharTfidf().fit(texts, y), Style().fit(texts, y),
                      Embeddings(self.embeddings).fit(texts, y)]
        self.classes = self.parts[0].classes
        return self

    def proba(self, texts):
        return np.mean([p.proba(texts) for p in self.parts], axis=0)


# ----------------------------------------------------------------------------- protocol

def embed_all(texts: list[str]) -> dict[str, np.ndarray]:
    cache = RESULTS / "embeddings.npz"
    if cache.is_file():
        stored = np.load(cache)
        if stored["n"] == len(texts):
            return dict(zip(texts, stored["vectors"], strict=True))
    from fastembed import TextEmbedding
    model = TextEmbedding(EMBED_MODEL)
    vectors = np.array(list(model.embed(texts, batch_size=4)))
    RESULTS.mkdir(exist_ok=True)
    np.savez(cache, vectors=vectors, n=len(texts))
    return dict(zip(texts, vectors, strict=True))


def cross_validate(make, texts, y, *, repeats=REPEATS, seed=SEED):
    texts = np.array(texts, dtype=object)
    accs, f1s = [], []
    for r in range(repeats):
        pred = np.empty_like(y)
        for train, test in StratifiedKFold(FOLDS, shuffle=True, random_state=seed + r).split(texts, y):
            model = make().fit(list(texts[train]), y[train])
            pred[test] = model.classes[model.proba(list(texts[test])).argmax(1)]
        accs.append((pred == y).mean())
        f1s.append(f1_score(y, pred, average="macro"))
    return np.array(accs), np.array(f1s)


def permutation_p(make, texts, y, observed: float, n: int = 200) -> float:
    rng = np.random.default_rng(SEED)
    beats = sum(cross_validate(make, texts, rng.permutation(y), repeats=1)[0][0] >= observed
                for _ in range(n))
    return (beats + 1) / (n + 1)


def open_set_auroc(make, texts, y) -> float:
    texts = np.array(texts, dtype=object)
    scores, unknown = [], []
    for held in sorted(set(y)):
        known = y != held
        for train, test in StratifiedKFold(FOLDS, shuffle=True, random_state=SEED).split(
                texts[known], y[known]):
            k_texts, k_y = texts[known], y[known]
            model = make().fit(list(k_texts[train]), k_y[train])
            probe = list(k_texts[test]) + list(texts[~known])
            top = model.proba(probe).max(1)
            scores += list(top)
            unknown += [0] * len(test) + [1] * int((~known).sum())
            break  # one fold per held-out author keeps the held-out author's 10 files unseen
    return roc_auc_score(1 - np.array(unknown), scores)


def main() -> None:
    texts, y = load()
    emb = embed_all(texts)
    makers = {
        CurrentMLP.name: lambda: CurrentMLP(),
        CharTfidf.name: lambda: CharTfidf(),
        Style.name: lambda: Style(),
        Embeddings.name: lambda: Embeddings(emb),
        Ensemble.name: lambda: Ensemble(emb),
    }
    rows = {}
    for name, make in makers.items():
        accs, f1s = cross_validate(make, texts, y)
        rows[name] = {
            "accuracy": accs.mean(),
            "accuracy_ci": 1.96 * accs.std(ddof=1) / np.sqrt(len(accs)),
            "accuracy_min": accs.min(), "accuracy_max": accs.max(),
            "macro_f1": f1s.mean(),
            "open_set_auroc": open_set_auroc(make, texts, y),
        }
        print(f"{name:72s} {accs.mean():.3f} ± {rows[name]['accuracy_ci']:.3f}", flush=True)

    best = max(rows, key=lambda k: rows[k]["accuracy"])
    p_value = permutation_p(makers[best], texts, y, rows[best]["accuracy"])

    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "benchmark.json").write_text(json.dumps(
        {"rows": rows, "best": best, "permutation_p": p_value}, indent=2, default=float))
    lines = [
        "# Authorship benchmark",
        "",
        f"Generated by `python benchmark.py`. {len(texts)} files, {len(set(y))} authors; stratified "
        f"{FOLDS}-fold cross-validation repeated {REPEATS} times. Chance is 20%.",
        "",
        "| Model | Accuracy (95% CI over repeats) | Range over repeats | Macro-F1 | Unknown-author AUROC |",
        "|---|---|---|---|---|",
    ]
    for name, r in rows.items():
        mark = "**" if name == best else ""
        lines.append(f"| {mark}{name}{mark} | {100 * r['accuracy']:.1f}% ± {100 * r['accuracy_ci']:.1f} | "
                     f"{100 * r['accuracy_min']:.0f}–{100 * r['accuracy_max']:.0f}% | "
                     f"{r['macro_f1']:.3f} | {r['open_set_auroc']:.3f} |")
    lines += ["", f"Permutation test for the best model ({best.split('.')[0]}): p = {p_value:.4f} "
              "(200 label shuffles; the smallest possible value is 1/201 ≈ 0.005)."]
    (RESULTS / "benchmark.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
