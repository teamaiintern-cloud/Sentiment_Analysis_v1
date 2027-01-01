"""Lightweight CPU scikit-learn TF-IDF + LogisticRegression intent classifier."""

from __future__ import annotations

from functools import lru_cache

SEED_EXAMPLES = [
    ("I need my refund for the broken item", "refund_request"),
    ("Please refund my money right away", "refund_request"),
    ("I want my money back and return this order", "refund_request"),
    ("The zipper broke on day one", "product_defect"),
    ("The jacket zipper is broken and stitching failed", "product_defect"),
    ("Defective headphones arrived faulty", "product_defect"),
    ("The app crashed during checkout", "bug_report"),
    ("There is a bug on the login page", "bug_report"),
    ("I was charged twice on my invoice", "billing_issue"),
    ("Billing payment amount looks wrong", "billing_issue"),
    ("The courier is late and still waiting for delivery", "delivery_issue"),
    ("Delivery was very late and package never arrived", "delivery_issue"),
    ("Shipping took two weeks delayed", "delivery_issue"),
    ("Please add a dark mode feature", "feature_request"),
    ("I wish you would add detailed size charts", "feature_request"),
    ("Love the product, great quality, thank you", "praise"),
    ("The jacket is great and delivery was fast", "praise"),
    ("Excellent service and very fast shipping", "praise"),
    ("The package arrived today", "general_inquiry"),
    ("Just checking on my order status", "general_inquiry"),
]


@lru_cache
def _pipeline():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline

    texts = [row[0] for row in SEED_EXAMPLES]
    labels = [row[1] for row in SEED_EXAMPLES]
    model = Pipeline(
        [
            ("tfidf", TfidfVectorizer(ngram_range=(1, 2), min_df=1)),
            ("clf", LogisticRegression(max_iter=300)),
        ]
    )
    model.fit(texts, labels)
    return model


def predict_intent(text: str) -> tuple[str, float]:
    model = _pipeline()
    probabilities = model.predict_proba([text or ""])[0]
    index = int(probabilities.argmax())
    label = str(model.classes_[index])
    return label, float(probabilities[index])
