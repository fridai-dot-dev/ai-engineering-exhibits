"""
Synthetic sales-call fixture.

The project this exhibit came from ran on ~800 real recorded calls containing
customer names, phone numbers, email addresses and discussion of people's
immigration status. None of that is publishable, and free-text conversation
cannot be reliably de-identified by pattern matching — so it is not shipped in
any form. This module generates calls from scratch instead.

Every string below was written for this file. The generator reproduces the
*structure* the pipeline depends on — turn-separated transcripts, a speaker
sequence, a talk duration, and three latent call types with different
conversion behaviour — so `cluster_search.py` has something real to find.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from conversation_features import add_conversation_features

# Three latent call archetypes. The search should recover something like them.
_ARCHETYPES: dict[str, dict] = {
    "discovery": {
        "agent": [
            "Thanks for taking the time today, what got you looking at the data science course?",
            "Tell me where you are at with your career at the moment.",
            "The programme runs part time over six months, does that fit around your work?",
            "Most people come in wanting machine learning and stay for the career support.",
            "Class size is capped, so you get a lot of contact with the lead trainer.",
            "We can look at a payment plan if the course fees are the sticking point.",
        ],
        "caller": [
            "I have been in an analyst role for three years and want to move into data science.",
            "I am comfortable with SQL but I have not done much Python.",
            "Part time would work, I can do evenings after about 6:30 pm.",
            "What do the job outcomes actually look like afterwards?",
            "That sounds reasonable, what are the course fees?",
            "Okay, and is the payment plan interest free?",
        ],
        "turns": (10, 18),
        "duration": (900, 1800),
        "conversion": 0.45,
    },
    "price_objection": {
        "agent": [
            "I understand, let me walk you through the fee structure.",
            "The full time option is $12,000 and the part time is 9 thousand.",
            "There is an interest free payment plan over twelve months.",
            "A lot of people weigh it against the job guarantee.",
        ],
        "caller": [
            "That is a lot more than I was expecting to pay.",
            "I would need to think about $12,000 quite carefully.",
            "Can you send me the course outline and I will look at it.",
            "I am also comparing a computer science conversion degree.",
        ],
        "turns": (6, 10),
        "duration": (300, 700),
        "conversion": 0.12,
    },
    "brush_off": {
        "agent": [
            "Hi, this is a follow up about the enquiry you submitted online.",
            "No problem at all, I will send the course outline through by email.",
        ],
        "caller": [
            "Sorry, I am at work right now.",
            "I am not really looking any more.",
        ],
        "turns": (2, 4),
        "duration": (20, 120),
        "conversion": 0.01,
    },
}


def _build_call(rng: np.random.Generator, archetype: str) -> dict:
    spec = _ARCHETYPES[archetype]
    n_turns = int(rng.integers(spec["turns"][0], spec["turns"][1] + 1))

    turns: list[str] = []
    speakers: list[str] = []
    for i in range(n_turns):
        side = "agent" if i % 2 == 0 else "caller"
        turns.append(str(rng.choice(spec[side])))
        speakers.append(side)

    # Brush-offs skew heavily to one speaker rather than alternating cleanly.
    if archetype == "brush_off" and rng.random() < 0.5:
        turns.append(str(rng.choice(spec["agent"])))
        speakers.append("agent")

    return {
        "transcript": " ".join(turns),
        "turn_separated_transcript": "|".join(turns),
        "speaker_sequence": "|".join(speakers),
        "talk_duration": float(
            rng.integers(spec["duration"][0], spec["duration"][1] + 1)
        ),
        "archetype": archetype,
        "converted": int(rng.random() < spec["conversion"]),
    }


def make_calls(n: int = 240, random_state: int = 42) -> pd.DataFrame:
    """Generate `n` synthetic calls with conversational features attached."""
    rng = np.random.default_rng(random_state)
    names = list(_ARCHETYPES)
    weights = np.array([0.4, 0.35, 0.25])

    rows = [
        _build_call(rng, str(rng.choice(names, p=weights))) for _ in range(n)
    ]
    return add_conversation_features(pd.DataFrame(rows))


if __name__ == "__main__":
    calls = make_calls()
    print(calls.groupby("archetype")[
        ["word_count", "turn_count", "speaker_ratio", "talk_duration", "converted"]
    ].mean().to_string())
