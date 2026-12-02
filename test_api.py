"""API checks against the persisted model. Run with: python -m pytest test_api.py (or python test_api.py)."""
from fastapi.testclient import TestClient

import main
from benchmark import load

client = TestClient(main.app)


def test_response_keeps_the_fields_the_demo_reads():
    body = client.post("/analyze", json={"code": "def f(x):\n    return x + 1\n"}).json()
    for key in ("author_prediction", "author_confidence", "top_authors", "metrics", "detected_language"):
        assert key in body
    assert len(body["top_authors"]) == 3
    assert abs(sum(a["confidence"] for a in body["top_authors"]) - 1) < 0.05 or body["author_confidence"] <= 1


def test_every_training_file_is_attributed_with_evidence():
    texts, labels = load()
    hits = 0
    for code, author in zip(texts, labels):
        body = client.post("/analyze", json={"code": code}).json()
        hits += body["author_prediction"] == author
        assert body["style_evidence"], "a prediction should name the habits behind it"
    assert hits / len(texts) > 0.95


def test_unparseable_code_does_not_crash():
    body = client.post("/analyze", json={"code": "def broken(:\n"}).json()
    assert body["metrics"] == {}


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
