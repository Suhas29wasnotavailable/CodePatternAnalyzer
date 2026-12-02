"""Fit the served authorship model and write it to model.json.

The served model is the benchmark's best: 24 stylometric features (stylometry.py), standardised,
then multinomial logistic regression. It is stored as plain JSON -- scaler statistics, coefficients,
classes -- and scored with numpy in main.py, so the API cold-starts without training anything (the
roadmap item this closes) and the file loads under any scikit-learn version, with no pickle to trust.

It also calibrates the "unknown author" threshold. Each author is held out in turn; the model is
trained on the other four and scores both held-out files of known authors and every file of the
unseen one. The threshold is the top-class probability that keeps 90% of known-author files; below
it the API reports that the code may be by someone outside the training set.

    python train.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from benchmark import load
from stylometry import STYLE_NAMES, style

ROOT = Path(__file__).resolve().parent
KNOWN_RECALL = 0.90


def fit(x: np.ndarray, y: np.ndarray):
    return make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=5000)).fit(x, y)


def unknown_threshold(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    known_scores, unknown_scores = [], []
    for held in sorted(set(y)):
        known = y != held
        train, test = next(StratifiedKFold(5, shuffle=True, random_state=42).split(x[known], y[known]))
        model = fit(x[known][train], y[known][train])
        known_scores += list(model.predict_proba(x[known][test]).max(1))
        unknown_scores += list(model.predict_proba(x[~known]).max(1))
    threshold = float(np.quantile(known_scores, 1 - KNOWN_RECALL))
    rejected = float(np.mean(np.array(unknown_scores) < threshold))
    return threshold, rejected


def main() -> None:
    texts, y = load()
    x = np.array([style(t) for t in texts])
    model = fit(x, y)
    scaler, clf = model.named_steps["standardscaler"], model.named_steps["logisticregression"]
    threshold, rejected = unknown_threshold(x, y)
    payload = {
        "features": STYLE_NAMES,
        "classes": clf.classes_.tolist(),
        "mean": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(),
        "coef": clf.coef_.tolist(),
        "intercept": clf.intercept_.tolist(),
        "unknown_threshold": threshold,
        "unknown_rejection_rate": rejected,
        "trained_on": len(texts),
    }
    (ROOT / "model.json").write_text(json.dumps(payload, indent=1))
    print(f"model.json: {len(texts)} files, {len(payload['classes'])} authors; unknown-author "
          f"threshold {threshold:.3f} keeps {KNOWN_RECALL:.0%} of known files and flags "
          f"{rejected:.0%} of an unseen author's files")


if __name__ == "__main__":
    main()
