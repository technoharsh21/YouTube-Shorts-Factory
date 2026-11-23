from shorts_factory.subtitles.timing import _align_script_words_to_audio


def test_narration_captions_keep_all_script_words_when_asr_has_one_substitution() -> None:
    script_words = [
        ("s1", word) for word in ["With", "the", "house", "saved", "and", "time", "frozen"]
    ]
    audio_words = [
        (0.0, 0.1, "With", "s1"),
        (0.1, 0.2, "the", "s1"),
        (0.2, 0.3, "house", "s1"),
        (0.3, 0.4, "saved", "s1"),
        (0.4, 0.5, "in", "s1"),
        (0.5, 0.6, "time", "s1"),
        (0.6, 0.7, "frozen", "s1"),
    ]

    aligned = _align_script_words_to_audio(script_words, audio_words, max_duration_s=0.8)

    assert aligned is not None
    assert [word.text for word in aligned] == [word for _, word in script_words]
    assert aligned[-1].end_s <= 0.8
