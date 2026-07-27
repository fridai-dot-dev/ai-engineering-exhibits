"""
Silhouette-driven search for a call-segmentation model.

Searches jointly over (a) which conversational-shape features to combine with
the TF-IDF content vectors and (b) how many clusters to fit, scoring each
candidate by mean silhouette. Then checks whether the resulting segments say
anything about enrolment outcome — clusters that do not separate outcomes are
not worth shipping, however clean their silhouette.

This is the certification project's method, corrected. The original had four
defects worth naming, because finding them is the skill this exhibit is
actually evidence of:

1. The feature-subset loop ran over a single-column list, so
   `itertools.combinations` produced exactly one candidate. The search was
   scaffolding around a foregone conclusion.
2. Both the raw and the standardised copy of the shape features were stacked
   into the same matrix. The unscaled copy carried word counts in the hundreds
   into a Euclidean distance shared with TF-IDF weights in [0, 1], so it
   dominated the geometry.
3. `n_clusters` was pinned to 2 while a `best_n_clusters` variable implied it
   was being searched.
4. The PCA plot rendered `combined_features` as left by the final loop
   iteration rather than the best-scoring one, so the picture did not
   necessarily show the reported model.

Here the subsets are searched for real, features are scaled exactly once,
TF-IDF is reduced before it meets the shape features so neither block swamps
the other, k is searched, and the winning matrix is retained.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Sequence

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

from conversation_features import CONVERSATION_FEATURES, process_transcript

RANDOM_STATE = 42


@dataclass
class SearchResult:
    """The winning configuration and the evidence for it."""

    features: tuple[str, ...]
    n_clusters: int
    silhouette: float
    labels: np.ndarray = field(repr=False)
    matrix: np.ndarray = field(repr=False)

    def summary(self) -> str:
        return (
            f"features={list(self.features)} k={self.n_clusters} "
            f"silhouette={self.silhouette:.4f}"
        )


def build_tfidf_matrix(
    transcripts: Sequence[str],
    max_features: int = 5000,
    n_components: int = 100,
    random_state: int = RANDOM_STATE,
) -> np.ndarray:
    """Tokenise, vectorise, then reduce to a dense block for clustering.

    K-Means on raw high-dimensional TF-IDF is a well-known bad time: Euclidean
    distances concentrate and silhouette stops discriminating. Reducing first
    is not cosmetic, it is what makes the score mean anything.
    """
    processed = [" ".join(process_transcript(t)) for t in transcripts]
    tfidf = TfidfVectorizer(max_features=max_features)
    sparse = tfidf.fit_transform(processed)

    # Cannot ask for more components than the data supports.
    n_components = min(n_components, min(sparse.shape) - 1)
    if n_components < 2:
        return sparse.toarray()

    svd = TruncatedSVD(n_components=n_components, random_state=random_state)
    reduced = svd.fit_transform(sparse)
    return StandardScaler().fit_transform(reduced)


def search(
    tfidf_matrix: np.ndarray,
    features: pd.DataFrame,
    k_values: Sequence[int] = (2, 3, 4, 5),
    random_state: int = RANDOM_STATE,
) -> SearchResult:
    """Search feature subsets x k, maximising mean silhouette.

    Every subset is scaled independently, because standardising a matrix and
    then selecting columns from it is not the same as standardising the columns
    you selected.
    """
    best: SearchResult | None = None
    columns = list(features.columns)

    for size in range(1, len(columns) + 1):
        for subset in itertools.combinations(columns, size):
            scaled = StandardScaler().fit_transform(features[list(subset)])
            matrix = np.hstack((tfidf_matrix, scaled))

            for k in k_values:
                if k >= len(matrix):
                    continue
                labels = KMeans(
                    n_clusters=k, random_state=random_state, n_init=10
                ).fit_predict(matrix)

                # Degenerate partitions score undefined, not badly.
                if len(np.unique(labels)) < 2:
                    continue

                score = float(silhouette_score(matrix, labels))
                if best is None or score > best.silhouette:
                    best = SearchResult(subset, k, score, labels, matrix)

    if best is None:
        raise ValueError("no valid clustering found for the given data")
    return best


def outcome_separation(labels: np.ndarray, converted: pd.Series) -> pd.DataFrame:
    """Conversion rate per cluster — the test that decides if this is useful.

    A segmentation that splits calls neatly but spreads conversions evenly
    across the clusters has found structure with no bearing on the question.
    """
    frame = pd.DataFrame({"cluster": labels, "converted": converted.to_numpy()})
    table = frame.groupby("cluster")["converted"].agg(["size", "sum", "mean"])
    table.columns = ["calls", "conversions", "conversion_rate"]
    return table.sort_values("conversion_rate", ascending=False)


def main() -> None:
    from make_fixture import make_calls

    calls = make_calls(n=240, random_state=RANDOM_STATE)
    print(f"loaded {len(calls)} synthetic calls")

    tfidf_matrix = build_tfidf_matrix(calls["transcript"].tolist())
    print(f"content block: {tfidf_matrix.shape}")

    features = calls[list(CONVERSATION_FEATURES)]
    result = search(tfidf_matrix, features)

    print("\nbest configuration")
    print(" ", result.summary())

    print("\noutcome separation")
    print(outcome_separation(result.labels, calls["converted"]).to_string())


if __name__ == "__main__":
    main()
