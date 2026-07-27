# Model Selection Under a Weak Signal

From my Data Science & AI certification capstone (2024): does a change in
a basketball player's usage rate — how much of a team's offence runs
through them — predict the change in their efficiency rating the
following season?

Classical ML, no LLMs. Included because the judgement it demonstrates —
knowing when a model has found nothing, and saying so — transfers
directly to evaluating LLM systems, and most of this repo is the LLM
half of that story.

## What it does

- `pdf_table_parser.py` — recovers season statistics from league PDFs.
  `pdfplumber` silently merges visually-tight table rows into single
  cells joined by newlines, producing a DataFrame of the right shape
  with several players crushed into one row. Nothing raises and
  `df.head()` looks fine; the error surfaces later as impossible
  statistics. `expand_rows` reverses the merge, padding short columns so
  a genuinely empty cell doesn't shift the remaining values up.
- `model_selection.py` — linear regression vs tuned Random Forest vs
  tuned XGBoost, all inside imputer→scaler pipelines, with
  `GridSearchCV`, learning-curve diagnostics, and a one-standard-error
  selection rule.

## Running it

```bash
pip install scikit-learn pandas numpy xgboost pdfplumber
python pdf_table_parser.py   # demonstrates the row repair
python model_selection.py    # full comparison on a synthetic fixture
```

## The actual result

On the real data the ensembles lost. Tuned Random Forest and XGBoost
both reached R² 0.35 on held-out seasons; plain linear regression
reached 0.48. They were not underfit or badly tuned — there was not
enough structure to find, so the extra capacity went into memorising
noise. I shipped the linear model and reported that the signal was weak.

Learning curves are what turned that from an opinion into evidence.
`learning_curve_report` prints the train/validation gap at increasing
training sizes, which a single held-out score cannot show. On the
synthetic fixture the same signature is visible — at full training size
linear carries a gap of 5.8 while Random Forest and XGBoost carry 11.2
and 13.4 for no accuracy gain.

## Selecting on evidence rather than the leaderboard

The fixture is synthetic, so its numbers differ from the real project's
and the three models land within noise of each other:

```
model                       MSE     RMSE      R2     MAE   MSE se
XGBoost                   33.43     5.78   0.319    4.66     3.97
Linear Regression         34.33     5.86   0.301    4.78     4.07
Random Forest             34.40     5.87   0.299    4.71     4.11

best held-out MSE: XGBoost (33.43)
within one standard error: MSE <= 37.40
selected: Linear Regression — simplest model inside that band
  (XGBoost leads by 0.90 MSE, inside its own noise of +/-3.97 — not a real difference)
```

Held-out MSE is an estimate with its own standard error. Ranking on it
directly treats differences smaller than the measurement error as real,
and reliably crowns the most complex model on sampling noise alone. The
one-standard-error rule takes the best score, widens it by one standard
error, and picks the least complex model inside that band — here
correctly declining to prefer XGBoost's 0.90 MSE lead over its own
±3.97 noise.

This is the rule stated explicitly; in 2024 I reached the same
conclusion by reading learning curves and arguing it in prose.

## Data

No league data is in this repo — the source was a set of copyrighted
season PDFs plus a scraped debut-year lookup. `make_player_seasons`
synthesises player-seasons with the same shape and a comparably weak
signal so the comparison runs standalone. The parser demo builds its own
malformed table inline rather than shipping a PDF.
