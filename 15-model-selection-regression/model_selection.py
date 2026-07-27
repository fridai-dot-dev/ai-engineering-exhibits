"""
Model selection under a weak signal: linear vs random forest vs gradient boosting.

From my Data Science & AI certification capstone (2024). The question was
whether a change in a player's usage rate — how much of a team's offence runs
through them — predicts the change in their efficiency rating the following
season.

The finding was that it barely does, and that the honest response to a weak
signal is the simplest model that fits it. Tuned Random Forest and XGBoost both
landed at R² 0.35 on held-out data while plain linear regression reached 0.48.
The ensembles were not underfit or badly tuned; there was not enough structure
for them to find, so their extra capacity went into memorising noise. Learning
curves are what made that visible rather than a matter of opinion:
`learning_curve_report` prints the train/validation gap that a single
train-test score hides.

Reported here as run: the ensembles lost, and shipping the linear model was the
correct call.

The real data came from league PDFs (see `pdf_table_parser.py`) and a scraped
debut-year lookup. `make_player_seasons` synthesises a set with the same shape
and a comparably weak signal so this file runs standalone.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import GridSearchCV, learning_curve, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

try:
    from xgboost import XGBRegressor
except ImportError:  # pragma: no cover - exercised only without the extra
    XGBRegressor = None

RANDOM_STATE = 42
TARGET = "PER_change"

FEATURES: tuple[str, ...] = (
    "GP", "MIN", "eFG%", "TS%", "TOV%", "AST%", "STL%", "BLK%", "FTR", "3PR",
    "dRB%", "oRB%", "USG%", "PER", "WS", "season", "USG%_change", "debut_age",
    "height", "college_years",
)


# Complexity ordering, declared rather than inferred. Used by the one-standard-
# error rule below to break ties in favour of the model that is cheaper to
# serve, easier to explain, and less able to memorise.
COMPLEXITY_RANK: dict[str, int] = {
    "Linear Regression": 0,
    "Random Forest": 1,
    "XGBoost": 2,
}


@dataclass
class Evaluation:
    name: str
    mse: float
    rmse: float
    r2: float
    mae: float
    mse_stderr: float

    def row(self) -> str:
        return (f"{self.name:<22} {self.mse:>8.2f} {self.rmse:>8.2f} "
                f"{self.r2:>7.3f} {self.mae:>7.2f} {self.mse_stderr:>8.2f}")


def make_player_seasons(n: int = 420, random_state: int = RANDOM_STATE
                        ) -> pd.DataFrame:
    """Synthesise player-seasons with a deliberately weak, mostly-linear signal.

    Shaped to match the real problem: a modest linear effect from usage change,
    a smaller interaction, and noise large enough that added model capacity has
    nothing to earn. Missing values are injected because the real ingest had
    them and the pipeline has to handle them.
    """
    rng = np.random.default_rng(random_state)

    frame = pd.DataFrame({
        "GP": rng.integers(5, 40, n).astype(float),
        "MIN": rng.normal(600, 250, n).clip(20),
        "eFG%": rng.normal(0.48, 0.06, n).clip(0.2, 0.75),
        "TS%": rng.normal(0.52, 0.06, n).clip(0.25, 0.8),
        "TOV%": rng.normal(0.14, 0.04, n).clip(0.02),
        "AST%": rng.normal(0.15, 0.08, n).clip(0),
        "STL%": rng.normal(0.02, 0.01, n).clip(0),
        "BLK%": rng.normal(0.02, 0.02, n).clip(0),
        "FTR": rng.normal(0.25, 0.1, n).clip(0),
        "3PR": rng.normal(0.35, 0.15, n).clip(0, 1),
        "dRB%": rng.normal(0.13, 0.05, n).clip(0),
        "oRB%": rng.normal(0.05, 0.03, n).clip(0),
        "USG%": rng.normal(0.20, 0.05, n).clip(0.05, 0.45),
        "PER": rng.normal(13, 5, n),
        "WS": rng.normal(2.0, 1.5, n),
        "season": rng.integers(1990, 2025, n).astype(float),
        "USG%_change": rng.normal(0.0, 0.04, n),
        "debut_age": rng.normal(22, 2.5, n).clip(17, 34),
        "height": rng.normal(198, 9, n),
        "college_years": rng.integers(0, 5, n).astype(float),
    })

    # Weak linear effect, one mild interaction, and noise that dominates both.
    signal = (
        58.0 * frame["USG%_change"]
        - 0.28 * (frame["PER"] - frame["PER"].mean())
        + 22.0 * frame["USG%_change"] * (frame["MIN"] / frame["MIN"].mean())
        + 3.5 * (frame["eFG%"] - frame["eFG%"].mean())
    )
    frame[TARGET] = signal + rng.normal(0, 5.6, n)

    # The real ingest had gaps; make the imputer earn its place in the pipeline.
    for column in ("college_years", "height", "debut_age"):
        frame.loc[rng.random(n) < 0.08, column] = np.nan

    return frame


def _preprocessor() -> Pipeline:
    return Pipeline([
        ("imputer", SimpleImputer(strategy="mean")),
        ("scaler", StandardScaler()),
    ])


def build_candidates() -> dict[str, tuple[Pipeline, dict]]:
    """Model families with their search grids.

    The tree grids are deliberately capped — shallow depth, minimum leaf sizes,
    low learning rate. Those bounds came from watching the unconstrained
    versions memorise the training set.
    """
    candidates: dict[str, tuple[Pipeline, dict]] = {
        "Linear Regression": (
            Pipeline([("prep", _preprocessor()), ("model", LinearRegression())]),
            {},
        ),
        "Random Forest": (
            Pipeline([
                ("prep", _preprocessor()),
                ("model", RandomForestRegressor(random_state=RANDOM_STATE)),
            ]),
            {
                "model__n_estimators": [200, 400],
                "model__max_depth": [3, 5, 8],
                "model__min_samples_leaf": [4, 8],
                "model__min_samples_split": [8, 16],
            },
        ),
    }

    if XGBRegressor is not None:
        candidates["XGBoost"] = (
            Pipeline([
                ("prep", _preprocessor()),
                ("model", XGBRegressor(
                    random_state=RANDOM_STATE, eval_metric="rmse",
                    subsample=0.8, colsample_bytree=0.8,
                )),
            ]),
            {
                "model__n_estimators": [100, 300],
                "model__max_depth": [2, 3, 5],
                "model__learning_rate": [0.01, 0.05],
            },
        )
    return candidates


def evaluate(name: str, model, X_test, y_test) -> Evaluation:
    predictions = model.predict(X_test)
    squared_errors = (np.asarray(y_test) - np.asarray(predictions)) ** 2
    mse = float(mean_squared_error(y_test, predictions))
    return Evaluation(
        name=name,
        mse=mse,
        rmse=float(np.sqrt(mse)),
        r2=float(r2_score(y_test, predictions)),
        mae=float(mean_absolute_error(y_test, predictions)),
        # Held-out MSE is itself an estimate. Without its standard error there
        # is no way to tell a real difference from sampling noise.
        mse_stderr=float(squared_errors.std(ddof=1) / np.sqrt(len(squared_errors))),
    )


def select(results: list[Evaluation]) -> tuple[Evaluation, Evaluation, float]:
    """One-standard-error rule: simplest model statistically tied with the best.

    Picking the lowest MSE outright treats differences smaller than the
    measurement error as real, and reliably selects the most complex model on
    noise alone. Instead: take the best MSE, widen it by one standard error,
    and among every model inside that band choose the least complex.

    Returns `(selected, best_by_mse, threshold)`.
    """
    best = min(results, key=lambda r: r.mse)
    threshold = best.mse + best.mse_stderr
    tied = [r for r in results if r.mse <= threshold]
    selected = min(tied, key=lambda r: (COMPLEXITY_RANK.get(r.name, 99), r.mse))
    return selected, best, threshold


def learning_curve_report(name: str, model, X_train, y_train,
                          cv: int = 5) -> None:
    """Print train vs validation error as training data grows.

    A model whose training error keeps falling while validation error flattens
    or rises is memorising. A single held-out score cannot tell you that; the
    gap between the two curves can.
    """
    sizes, train_scores, valid_scores = learning_curve(
        model, X_train, y_train, cv=cv, n_jobs=-1,
        train_sizes=np.linspace(0.2, 1.0, 5),
        scoring="neg_mean_squared_error",
    )
    train_mse = -train_scores.mean(axis=1)
    valid_mse = -valid_scores.mean(axis=1)

    print(f"\n  {name} — learning curve")
    print(f"    {'n_train':>8} {'train MSE':>10} {'valid MSE':>10} {'gap':>8}")
    for n, train, valid in zip(sizes, train_mse, valid_mse):
        print(f"    {n:>8} {train:>10.2f} {valid:>10.2f} {valid - train:>8.2f}")


def main() -> None:
    data = make_player_seasons()
    X = data[list(FEATURES)]
    y = data[TARGET]

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.25, random_state=RANDOM_STATE
    )
    print(f"train={len(X_train)} test={len(X_test)} features={len(FEATURES)}")

    results: list[Evaluation] = []
    for name, (pipeline, grid) in build_candidates().items():
        if grid:
            search = GridSearchCV(
                pipeline, grid, cv=5, scoring="neg_mean_squared_error", n_jobs=-1
            )
            search.fit(X_train, y_train)
            model = search.best_estimator_
            print(f"\n{name}: best params {search.best_params_}")
        else:
            model = pipeline.fit(X_train, y_train)
            print(f"\n{name}: no hyperparameters to search")

        learning_curve_report(name, model, X_train, y_train)
        results.append(evaluate(name, model, X_test, y_test))

    print("\n" + "=" * 70)
    print(f"{'model':<22} {'MSE':>8} {'RMSE':>8} {'R2':>7} {'MAE':>7} {'MSE se':>8}")
    for result in sorted(results, key=lambda r: r.mse):
        print(result.row())

    selected, best, threshold = select(results)
    print(f"\nbest held-out MSE: {best.name} ({best.mse:.2f})")
    print(f"within one standard error: MSE <= {threshold:.2f}")
    print(f"selected: {selected.name} — simplest model inside that band")
    if selected.name != best.name:
        print(f"  ({best.name} leads by {selected.mse - best.mse:.2f} MSE, "
              f"inside its own noise of +/-{best.mse_stderr:.2f} — not a real "
              f"difference)")


if __name__ == "__main__":
    main()
