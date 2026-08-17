from stoa.config import Settings


def test_content_aware_extraction_defaults_off():
    # Ships OFF by default per the pre-committed eval decision rule: the real-Bedrock A/B on the
    # realistic corpus showed content-aware extraction was a statistical NULL (McNemar p=1.0) with
    # no measurable genre-slice lift and a hair-worse recall — so we don't keep it on without evidence.
    # The flag stays, so it's a one-line re-enable if a better instrument later measures a lift.
    assert Settings().content_aware_extraction is False
