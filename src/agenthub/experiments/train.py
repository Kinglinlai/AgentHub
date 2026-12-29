"""Training uses paired fit outcomes. Encoders are never fit on validation text."""

import warnings
from time import perf_counter_ns

import numpy as np
from scipy.sparse import csr_matrix, hstack
from sklearn.exceptions import ConvergenceWarning
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from ..scorer import Scorer, TOKEN, features, sigmoid


def train_pair(fit, validation, deadline, c, text, family, max_terms):
    scaler = StandardScaler()
    numeric = scaler.fit_transform([features(x.request, family) for x in fit])
    x_train = csr_matrix(numeric)
    x_valid = csr_matrix(scaler.transform([features(x.request, family) for x in validation]))
    vocab, idf = {}, []
    if text:
        tfidf = TfidfVectorizer(token_pattern=TOKEN.pattern, max_features=max_terms)
        train_words = tfidf.fit_transform(x.request.prompt for x in fit)
        valid_words = tfidf.transform(x.request.prompt for x in validation)
        x_train = hstack((x_train, train_words), format="csr")
        x_valid = hstack((x_valid, valid_words), format="csr")
        vocab = {word: int(idx) for word, idx in tfidf.vocabulary_.items()}
        idf = tfidf.idf_.tolist()

    coefficients, biases, fit_scores, valid_scores = [], [], [], []
    for name in ("standard", "premium"):
        labels = [getattr(x, name).success(deadline) for x in fit]
        model = LogisticRegression(C=c, solver="lbfgs", max_iter=1000, tol=1e-7)
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConvergenceWarning)
            model.fit(x_train, labels)
        coefficients.append(model.coef_[0].tolist())
        biases.append(float(model.intercept_[0]))
        fit_scores.append(model.decision_function(x_train).tolist())
        valid_scores.append(model.decision_function(x_valid).tolist())
    scorer = Scorer(family, scaler.mean_.tolist(), scaler.scale_.tolist(), vocab, idf,
                    coefficients, biases)
    return scorer, list(zip(*fit_scores)), list(zip(*valid_scores))


def check_export(scorer, validation, logits):
    max_error = 0.0
    extraction_ns = scoring_ns = 0
    for x, expected in zip(validation, logits, strict=True):
        t0 = perf_counter_ns()
        row = scorer.encode(x.request)
        t1 = perf_counter_ns()
        actual = tuple(map(sigmoid, scorer.logits(row)))
        t2 = perf_counter_ns()
        extraction_ns += t1 - t0
        scoring_ns += t2 - t1
        max_error = max(max_error, *(abs(p - sigmoid(z)) for p, z in zip(actual, expected)))
    if not np.isfinite(max_error) or max_error > 1e-5:
        raise ValueError(f"Exported model probability mismatch: {max_error}")
    return max_error, {"feature_us": extraction_ns / len(validation) / 1000,
                       "scoring_us": scoring_ns / len(validation) / 1000}


def calibration(validation, logits, deadline):
    result = {}
    for j, name in enumerate(("standard", "premium")):
        p = np.array([sigmoid(pair[j]) for pair in logits])
        y = np.array([getattr(x, name).success(deadline) for x in validation])
        bins = []
        for k in range(10):
            mask = np.minimum((p * 10).astype(int), 9) == k
            if mask.any():
                bins.append(dict(bin=k, n=int(mask.sum()), predicted=float(p[mask].mean()),
                                 observed=float(y[mask].mean())))
        result[name] = {"brier": float(np.mean((p - y) ** 2)), "bins": bins}
    return result
