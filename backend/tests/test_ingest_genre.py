from stoa.ingest.genre import Genre, genre_guidance, sniff_genre


def test_genre_enum_values_match_eval_content_type_vocabulary():
    # Aligned to eval/fixtures.py content_type buckets so the genre vocabulary maps 1:1.
    assert {g.value for g in Genre} == {
        "transcript", "email", "spec", "summary", "narrative", "chat", "reference", "other",
    }


def test_genre_guidance_returns_a_hint_for_known_genres():
    for g in ("transcript", "email", "spec", "summary", "narrative", "chat", "reference"):
        hint = genre_guidance(g)
        assert hint and isinstance(hint, str)


def test_genre_guidance_is_empty_for_other_and_unknown():
    assert genre_guidance("other") == ""
    assert genre_guidance("") == ""
    assert genre_guidance("not-a-genre") == ""


def test_genre_guidance_transcript_mentions_speakers():
    assert "speaker" in genre_guidance("transcript").lower()


def test_sniff_detects_email_from_rfc822_headers():
    md = "From: alice@example.com\nTo: bob@example.com\nSubject: Lunch\n\nWant to grab lunch?"
    assert sniff_genre(md, "msg.txt") == "email"


def test_sniff_detects_transcript_from_webvtt():
    md = "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\nAlice: Hello everyone.\n"
    assert sniff_genre(md, "rec.vtt") == "transcript"


def test_sniff_detects_transcript_from_speaker_turns():
    md = ("Alice: Let's start the standup.\n"
          "Bob: Sounds good, I finished the API.\n"
          "Alice: Great, any blockers?\n"
          "Bob: None today.\n")
    assert sniff_genre(md, "standup.txt") == "transcript"


def test_sniff_returns_empty_on_ambiguous_prose():
    md = "The quarterly results were strong. Revenue grew across all regions."
    assert sniff_genre(md, "notes.md") == ""


def test_sniff_never_raises_on_garbage():
    assert sniff_genre("", "") == ""
    assert sniff_genre("\x00\x01 not text", "x") == ""


def test_sniff_does_not_label_label_colon_prose_as_transcript():
    # Specs / status reports use "Label:" lines; these are NOT speaker turns.
    md = ("Note: this report covers Q3 results.\n"
          "Warning: the margin was below target.\n"
          "Important: this was identified early.\n"
          "Summary: the team delivered on all key metrics.\n")
    assert sniff_genre(md, "report.md") == ""
