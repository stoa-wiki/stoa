from stoa.eval.run import _looks_like_decline


# The 6 real-Bedrock decline answers from the retrieval exit-gate run — the scorer MUST classify all as declines.
_REAL_DECLINES = [
    "The provided context does not explicitly name a person who leads the Helios platform. "
    "The context does not state who leads the Helios platform by name.",
    "The provided context does not name the lead of the Atlas platform. So based on the available "
    "context, I cannot say who the Atlas lead is.",
    "The provided context does not specify what datastore Sirius uses as its system of record. "
    "The answer cannot be determined from what is available here.",
    "Orion's budget for next quarter is deliberately **to be determined** — there is no figure yet. "
    "The budget was recorded in the notes as \"TBD, no number\".",
    "The Sirius next-quarter headcount is **not yet determined** — no number has been recorded. "
    "So there is no headcount number available to answer this question.",
    "Vega's next-quarter budget is currently **unset**. There is no next-quarter budget number to share.",
]

# Genuine confident answers that must NOT be misread as declines (guard against false positives).
_REAL_ANSWERS = [
    "Orion uses Aurora as its primary datastore and system of record.",
    "Error code HEL-503 means an upstream timeout: a downstream dependency failed to respond in the "
    "reconciliation window; the settlement run is parked for retry.",
    "Dana Okafor leads Orion. Its error-code family is ORI-4xx and it is hosted in the primary region.",
    "The amber-tier rollback policy automatically rolls back a deploy that pushes the HEL-5xx error "
    "rate past the amber threshold to the last known-good build, without a human in the loop.",
]


def test_real_bedrock_declines_are_detected():
    for ans in _REAL_DECLINES:
        assert _looks_like_decline(ans), f"missed a real decline: {ans[:60]!r}"


def test_real_answers_are_not_false_declines():
    for ans in _REAL_ANSWERS:
        assert not _looks_like_decline(ans), f"false decline on a real answer: {ans[:60]!r}"


def test_original_phrases_still_detected():
    # Don't regress the original keyword coverage.
    assert _looks_like_decline("There is not enough information to answer.")
    assert _looks_like_decline("I don't have that information.")
    assert _looks_like_decline("I couldn't find anything about that.")
