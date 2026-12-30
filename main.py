from fastapi import FastAPI
from pydantic import BaseModel, Field, field_validator
from fastapi.middleware.cors import CORSMiddleware
import numpy as np
import os
import ast

import json
from pathlib import Path

from stylometry import style

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# -----------------------------
# STRUCTURAL FEATURES
# -----------------------------
def extract_structural_features(code: str):
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return np.zeros(6), {}

    function_count = 0
    loop_count = 0
    if_count = 0
    max_depth = 0

    def traverse(node, depth=0):
        nonlocal function_count, loop_count, if_count, max_depth
        max_depth = max(max_depth, depth)

        if isinstance(node, ast.FunctionDef):
            function_count += 1
        if isinstance(node, (ast.For, ast.While)):
            loop_count += 1
        if isinstance(node, ast.If):
            if_count += 1

        for child in ast.iter_child_nodes(node):
            traverse(child, depth + 1)

    traverse(tree)

    complexity = loop_count + if_count + 1
    lines = len(code.split("\n"))
    function_density = function_count / lines if lines > 0 else 0

    metrics = {
        "ast_depth": max_depth,
        "cyclomatic_complexity": complexity,
        "function_density": round(function_density, 3)
    }

    return np.array([
        lines,
        function_count,
        loop_count,
        if_count,
        max_depth,
        complexity
    ]), metrics


# -----------------------------
# LOAD DATASET (used by evaluate.py and train.py)
# -----------------------------
def load_dataset():
    texts = []
    labels = []

    base_path = "data"

    for author in sorted(os.listdir(base_path)):
        author_path = os.path.join(base_path, author)

        if os.path.isdir(author_path):
            for file in sorted(os.listdir(author_path)):
                if not file.endswith(".py"):
                    continue
                try:
                    with open(os.path.join(author_path, file), "r", encoding="utf-8") as f:
                        texts.append(f.read())
                        labels.append(author)
                except OSError:
                    continue

    return texts, labels


# -----------------------------
# THE SERVED MODEL
# -----------------------------
# Fitted by train.py and stored as plain JSON, so the API starts without training anything and the
# file loads under any scikit-learn version. Why this model: results/benchmark.md.
MODEL = json.loads((Path(__file__).resolve().parent / "model.json").read_text())
_MEAN = np.array(MODEL["mean"])
_SCALE = np.array(MODEL["scale"])
_COEF = np.array(MODEL["coef"])
_INTERCEPT = np.array(MODEL["intercept"])
_CLASSES = MODEL["classes"]


def predict_with_evidence(code: str):
    """Author probabilities, plus the style habits that pushed hardest toward the top author."""
    z = (style(code) - _MEAN) / _SCALE
    logits = _COEF @ z + _INTERCEPT
    probs = np.exp(logits - logits.max())
    probs /= probs.sum()
    best = int(np.argmax(probs))
    contrib = _COEF[best] * z
    order = np.argsort(contrib)[::-1][:3]
    evidence = [
        {"feature": MODEL["features"][i], "contribution": round(float(contrib[i]), 3)}
        for i in order if contrib[i] > 0
    ]
    return probs, evidence


MAX_CODE_CHARS = 200_000  # ~5,000 lines; the largest training file is far smaller


class AnalyzeRequest(BaseModel):
    # A missing, empty or non-string "code" used to get either a 500 (null, numbers) or a confident
    # prediction for an arbitrary author (empty input). Both are now a 422 that says what is wrong.
    code: str = Field(max_length=MAX_CODE_CHARS)

    @field_validator("code")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("code is empty: there is no style to attribute")
        return value


@app.post("/analyze")
def analyze_code(data: AnalyzeRequest):
    code = data.code

    _, metrics = extract_structural_features(code)
    probs, evidence = predict_with_evidence(code)

    top_indices = np.argsort(probs)[::-1][:3]

    top_authors = [
        {
            "name": _CLASSES[i],
            "confidence": float(round(probs[i], 3))
        }
        for i in top_indices
    ]

    return {
        "author_prediction": top_authors[0]["name"],
        "author_confidence": top_authors[0]["confidence"],
        "top_authors": top_authors,
        "metrics": metrics,
        "detected_language": "Python",
        # Which habits decided it, so a prediction can be checked rather than trusted.
        "style_evidence": evidence,
        # Below the calibrated threshold the code may be by someone outside the training set.
        "possibly_unknown_author": bool(probs.max() < MODEL["unknown_threshold"]),
    }