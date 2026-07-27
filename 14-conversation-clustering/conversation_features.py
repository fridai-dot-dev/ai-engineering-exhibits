"""
Conversation feature engineering for sales-call transcripts.

Extracted from a Data Science & AI certification project that segmented ~800
recorded sales calls from an education provider's telephony system. The source
data (real customer transcripts, names, phone numbers, emails) is confidential
and is not reproduced here — `make_fixture.py` synthesises transcripts with the
same shape so this module runs standalone.

Three pieces here matter more than the clustering that consumes them:

1. `normalise_money_and_time` collapses the money and time expressions that
   dominate a sales conversation into single tokens. "$5,000", "5 thousand" and
   "$5000" are one concept, not three, and a bag-of-words model that treats
   them separately is learning transcription formatting rather than meaning.
   It also strips a class of incidental personal detail before vectorising.

2. `collapse_key_terms` rewrites domain phrases into single tokens *before*
   tokenisation, so "machine learning" survives as `machinelearning` instead of
   splitting into two individually-meaningless high-frequency words.

3. `stem_preserving_key_terms` stems everything except those domain tokens,
   which are mapped back to their original form. Plain Porter stemming would
   mangle exactly the vocabulary the segmentation depends on.

NLTK supplies the stopword list and stemmer when it is installed; a small
built-in fallback keeps the module runnable without the NLTK corpora download.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Iterable, Sequence

import numpy as np
import pandas as pd

# Domain vocabulary that must survive tokenisation as single units. Abridged
# from the project's full list; the pattern is what matters, not the entries.
KEY_TERMS: tuple[str, ...] = (
    "artificialintelligence",
    "bigdata",
    "careercoaching",
    "careersupport",
    "classsize",
    "computerscience",
    "coursefees",
    "courseoutline",
    "dataanalyst",
    "dataengineer",
    "datascience",
    "datascientist",
    "feestructure",
    "fulltime",
    "inperson",
    "interestfree",
    "jobguarantee",
    "joboutcomes",
    "machinelearning",
    "neuralnetwork",
    "onlinelearning",
    "parttime",
    "paymentplan",
    "softwareengineering",
    "webdevelopment",
)

# Conversational filler that carries no segmentation signal. Domain-specific:
# these are the words a sales call is made of, and leaving them in swamps the
# TF-IDF space.
FILLER_STOPWORDS: frozenset[str] = frozenset(
    {"mm", "hmm", "mmhmm", "yeah", "yep", "yup", "okay", "oh", "like",
     "know", "get", "go", "sort", "no", "yes", ""}
)

_FALLBACK_STOPWORDS: frozenset[str] = frozenset(
    {"a", "about", "above", "after", "again", "all", "am", "an", "and", "any",
     "are", "as", "at", "be", "because", "been", "before", "being", "below",
     "between", "both", "but", "by", "can", "did", "do", "does", "doing",
     "down", "during", "each", "few", "for", "from", "further", "had", "has",
     "have", "having", "he", "her", "here", "hers", "him", "his", "how", "i",
     "if", "in", "into", "is", "it", "its", "just", "me", "more", "most", "my",
     "not", "now", "of", "off", "on", "once", "only", "or", "other", "our",
     "out", "over", "own", "same", "she", "should", "so", "some", "such",
     "than", "that", "the", "their", "them", "then", "there", "these", "they",
     "this", "those", "through", "to", "too", "under", "until", "up", "very",
     "was", "we", "were", "what", "when", "where", "which", "while", "who",
     "whom", "why", "will", "with", "you", "your"}
)


def _load_stopwords() -> frozenset[str]:
    """NLTK's English stopwords when available, else a built-in list."""
    try:
        from nltk.corpus import stopwords

        return frozenset(stopwords.words("english")) | FILLER_STOPWORDS
    except Exception:
        return _FALLBACK_STOPWORDS | FILLER_STOPWORDS


def _load_stemmer():
    """NLTK's PorterStemmer when available, else naive suffix stripping.

    The original project used PorterStemmer. The fallback exists so this file
    runs without a corpora download; it is not equivalent and is not intended
    to be.
    """
    try:
        from nltk.stem import PorterStemmer

        return PorterStemmer().stem
    except Exception:

        def _stem(word: str) -> str:
            for suffix in ("ingly", "edly", "ing", "ed", "ly", "es", "s"):
                if len(word) > len(suffix) + 2 and word.endswith(suffix):
                    return word[: -len(suffix)]
            return word

        return _stem


# ---------------------------------------------------------------------------
# Text normalisation
# ---------------------------------------------------------------------------

_SPECIAL_CHAR_SUBSTITUTIONS: tuple[tuple[str, str], ...] = (
    (r"[˗─−–‒—―]", "-"),
    (r"[«»“”¨]", '"'),
    (r"[‘’‛]", "'"),
)


def light_clean(text: str) -> str:
    """Normalise punctuation and whitespace without altering wording."""
    for pattern, replacement in _SPECIAL_CHAR_SUBSTITUTIONS:
        text = re.sub(pattern, replacement, text)
    text = text.replace("\r", "\n")
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(r"\n+", "\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def normalise_money_and_time(text: str) -> str:
    """Collapse money and time expressions into single canonical tokens.

    "5 thousand", "$5,000" and "$5000" all become `DOLLAR_5000`; "2:30 pm"
    becomes `TIME_230pm`. Format variants of one amount stop being independent
    features.
    """
    # Spelled-out thousands, guarding against "10 thousand" vs a clock reading.
    text = re.sub(
        r"(\d+)\s*thousand(?!\s*(?:AM|PM))",
        lambda m: f"${int(m.group(1)):,}000",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"(\d+(?:,\d{3})*(?:\.\d{2})?)\s*dollars", r"$\1", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"\$\$(\d+)", lambda m: f"${int(m.group(1)):,}", text)

    # Canonical single token, commas dropped so $5,000 == $5000.
    text = re.sub(
        r"\$\s*(\d+(?:,\d{3})*(?:\.\d{2})?)",
        lambda m: f"DOLLAR_{m.group(1).replace(',', '')}",
        text,
    )
    text = re.sub(
        r"\b(\d{1,2}):(\d{2})\s*([AaPp][Mm])?\b",
        lambda m: "TIME_{}{}{}".format(
            int(m.group(1)), m.group(2), (m.group(3) or "").lower()
        ),
        text,
    )
    return text


def _key_term_patterns() -> dict[re.Pattern[str], str]:
    """Build `machine learning|machine-learning -> machinelearning` patterns.

    Derived from KEY_TERMS rather than hand-maintained alongside it, so the two
    cannot drift apart. Terms are split on the known vocabulary words they are
    built from.
    """
    vocabulary = (
        "artificial|intelligence|big|data|career|coaching|support|class|size|"
        "computer|science|course|fees|outline|analyst|engineer|scientist|fee|"
        "structure|full|part|time|in|person|interest|free|job|guarantee|"
        "outcomes|machine|learning|neural|network|online|payment|plan|"
        "software|engineering|web|development"
    )
    words = set(vocabulary.split("|"))
    patterns: dict[re.Pattern[str], str] = {}
    for term in KEY_TERMS:
        parts = _split_into_words(term, words)
        if len(parts) < 2:
            continue
        joined = r"[\s-]?".join(parts)
        patterns[re.compile(rf"\b{joined}s?\b", re.IGNORECASE)] = term
    return patterns


def _split_into_words(term: str, vocabulary: set[str]) -> list[str]:
    """Greedy longest-match split of a concatenated term into known words."""
    parts: list[str] = []
    index = 0
    while index < len(term):
        for end in range(len(term), index, -1):
            if term[index:end] in vocabulary:
                parts.append(term[index:end])
                index = end
                break
        else:
            return []
    return parts


_KEY_TERM_PATTERNS = _key_term_patterns()


def collapse_key_terms(text: str) -> str:
    """Rewrite multi-word domain phrases as single tokens before tokenising."""
    for pattern, replacement in _KEY_TERM_PATTERNS.items():
        text = pattern.sub(replacement, text)
    return text


def preprocess(text: str) -> str:
    """Full text normalisation, in the order the steps depend on each other."""
    return collapse_key_terms(normalise_money_and_time(light_clean(text)))


# ---------------------------------------------------------------------------
# Tokenisation
# ---------------------------------------------------------------------------


def tokenise(text: str) -> list[str]:
    """Lowercase word tokens, preserving DOLLAR_/TIME_ buckets and key terms."""
    return re.findall(r"[A-Z]+_[a-z0-9]+|[a-zA-Z][a-zA-Z0-9']*", text)


def remove_stopwords(tokens: Iterable[str],
                     stop_words: frozenset[str] | None = None) -> list[str]:
    stop_words = _load_stopwords() if stop_words is None else stop_words
    return [t for t in tokens if t.lower() not in stop_words]


def stem_preserving_key_terms(tokens: Sequence[str],
                              key_terms: Sequence[str] = KEY_TERMS) -> list[str]:
    """Stem tokens, but restore domain terms to their unstemmed form.

    Porter stemming turns `datascience` into `datasci` and `joboutcomes` into
    `joboutcom`. Those are the features the segmentation is built on, so they
    are mapped back after stemming rather than excluded from it — a token that
    stems onto a key term is treated as that key term.
    """
    stem = _load_stemmer()
    stem_to_term: dict[str, set[str]] = defaultdict(set)
    for term in key_terms:
        stem_to_term[stem(term.lower())].add(term)

    result: list[str] = []
    for token in tokens:
        if token.startswith(("DOLLAR_", "TIME_")):
            result.append(token)
            continue
        stemmed = stem(token.lower())
        result.extend(sorted(stem_to_term[stemmed]) if stemmed in stem_to_term
                      else [stemmed])
    return result


def process_transcript(text: str) -> list[str]:
    """Raw transcript -> model-ready token list."""
    return stem_preserving_key_terms(remove_stopwords(tokenise(preprocess(text))))


# ---------------------------------------------------------------------------
# Conversational features
# ---------------------------------------------------------------------------
#
# These sit alongside the TF-IDF vectors. They describe the *shape* of a
# conversation rather than its content, which is what distinguishes a
# discovery call from a voicemail or a two-minute brush-off.


def word_count(text: str) -> int:
    return len(text.split())


def turn_count(turn_separated: str, separator: str = "|") -> int:
    return turn_separated.count(separator) + 1


def average_turn_length(turn_separated: str, separator: str = "|") -> float:
    turns = turn_separated.split(separator)
    return float(np.mean([word_count(turn) for turn in turns])) if turns else 0.0


def speaker_ratio(speaker_sequence: str, separator: str = "|") -> float:
    """Turns taken by the dominant speaker over those of the second speaker.

    ~1.0 is a balanced two-way conversation; a high ratio means one party
    talked at the other. Returns 0.0 for a single-speaker recording
    (voicemail), which is a meaningful category rather than missing data.
    """
    speakers = [s for s in speaker_sequence.split(separator) if s]
    if len(set(speakers)) < 2:
        return 0.0
    counts = sorted(
        (speakers.count(s) for s in set(speakers)), reverse=True
    )
    return counts[0] / counts[1]


CONVERSATION_FEATURES: tuple[str, ...] = (
    "word_count",
    "turn_count",
    "avg_turn_length",
    "speaker_ratio",
    "talk_duration",
)


def add_conversation_features(df: pd.DataFrame) -> pd.DataFrame:
    """Attach the conversational shape features to a transcript frame.

    Expects `transcript`, `turn_separated_transcript` and `speaker_sequence`
    columns; `talk_duration` is passed through from the telephony record.
    """
    out = df.copy()
    out["word_count"] = out["transcript"].apply(word_count)
    out["turn_count"] = out["turn_separated_transcript"].apply(turn_count)
    out["avg_turn_length"] = out["turn_separated_transcript"].apply(
        average_turn_length
    )
    out["speaker_ratio"] = out["speaker_sequence"].apply(speaker_ratio)
    return out
