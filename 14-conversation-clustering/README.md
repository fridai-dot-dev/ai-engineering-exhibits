# Conversation Feature Engineering + Cluster Search

From my Data Science & AI certification project (2024): segmenting ~800
recorded sales calls from an education provider's telephony system to
test whether how a call is *conducted* predicts whether it converts.

Classical ML, no LLMs — included here because most of this repo is
agentic/LLM infrastructure and the foundations underneath it should be
inspectable too.

## What it does

- `conversation_features.py` — text normalisation and conversational
  feature engineering. Money and time expressions collapse into single
  canonical tokens (`$5,000`, `5 thousand` and `$5000` all become
  `DOLLAR_5000`); multi-word domain phrases collapse before tokenisation
  so `machine learning` survives as one feature; stemming preserves
  those domain tokens rather than mangling them into `datasci`. Shape
  features (turn count, speaker ratio, average turn length, talk
  duration) describe the conversation rather than its content.
- `cluster_search.py` — searches feature subsets × k jointly, scoring by
  mean silhouette, then checks conversion rate per cluster. TF-IDF is
  reduced with SVD before it meets the shape features, because K-Means
  on raw high-dimensional TF-IDF concentrates distances and makes the
  silhouette score meaningless.
- `make_fixture.py` — generates synthetic calls with three latent
  archetypes so the pipeline runs standalone.

## Running it

```bash
pip install scikit-learn pandas numpy   # nltk optional, see below
python cluster_search.py
```

Output on the synthetic fixture — the search recovers all three planted
archetypes and they separate cleanly on outcome:

```
best configuration
  features=['word_count', 'turn_count', 'avg_turn_length', 'speaker_ratio', 'talk_duration'] k=3 silhouette=0.2052

outcome separation
         calls  conversions  conversion_rate
cluster                                     
0           90           39         0.433333
1           77            7         0.090909
2           73            0         0.000000
```

NLTK supplies the stopword list and Porter stemmer when installed; a
built-in fallback keeps the module runnable without the corpora
download. The original used NLTK.

## What I fixed from my own coursework

The search method is the one I wrote in 2024, corrected. Four defects,
named because finding them is the part worth showing:

1. The feature-subset loop iterated over a single-column list, so
   `itertools.combinations` yielded exactly one candidate — search
   scaffolding around a foregone conclusion.
2. Raw *and* standardised copies of the shape features were stacked into
   one matrix, so unscaled word counts in the hundreds shared a
   Euclidean distance with TF-IDF weights in [0,1] and dominated it.
3. `n_clusters` was pinned to 2 while a `best_n_clusters` variable
   implied it was being searched.
4. The PCA plot rendered the last loop iteration's matrix rather than
   the best-scoring one, so the picture need not have shown the reported
   model.

## Data

**No real data is in this repo and none will be.** The source corpus is
real customer call transcripts containing names, phone numbers, email
addresses and discussion of individuals' visa and residency status.
Conversational free text cannot be reliably de-identified by pattern
matching, so the corpus is excluded entirely rather than scrubbed, along
with the notebook's stored outputs — rendered dataframe previews were
the largest single leak surface in the original. Every string in
`make_fixture.py` was written for this file.

The pipeline is the exhibit.
