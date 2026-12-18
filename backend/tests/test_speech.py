from types import SimpleNamespace

from app.services import transcription


def test_transcription_preserves_script_and_times(monkeypatch):
    def transcribe(path, **options):
        assert options["language"] is None
        assert options["task"] == "transcribe" and options["vad_filter"]
        return iter(
            [
                SimpleNamespace(text="हिन्दी and English", start=5.2, end=8.9, no_speech_prob=0.04),
                SimpleNamespace(text="noise", start=11.0, end=12.0, no_speech_prob=0.94),
            ]
        ), SimpleNamespace(language="hi", duration=18.0)

    monkeypatch.setattr(transcription, "get_whisper_model", lambda: SimpleNamespace(transcribe=transcribe))
    rows, language, duration = transcription.transcribe_audio("unused")
    assert language == "hi" and duration == 18.0
    assert rows == [{"segment_index": 0, "text": "हिन्दी and English", "start": 5.2, "end": 8.9, "speaker": None}]


def test_no_speech_after_vad(monkeypatch):
    monkeypatch.setattr(
        transcription,
        "get_whisper_model",
        lambda: SimpleNamespace(
            transcribe=lambda *a, **k: ([], SimpleNamespace(duration_after_vad=0, duration=30))
        ),
    )
    assert transcription.transcribe_audio("unused") == ([], None, 30)


def test_translation_and_subtitles(lecture, monkeypatch):
    from app import main

    client, base = lecture
    monkeypatch.setattr(main.settings, "llm_base_url", "http://test.invalid")
    monkeypatch.setattr(
        main, "generate", lambda *a, **k: '[{"index":1,"text":"x = 1"},{"index":0,"text":"数学 π = 3.14"}]'
    )
    rows = client.post(base + "/translate", json={"language": "ja"}).json()["segments"]
    assert rows[0]["start"] == 2 and rows[0]["text"] == "数学 π = 3.14"
    assert "00:00:02.000" in client.get(base + "/subtitles/ja?fmt=vtt").text
    assert "हिन्दी" in client.get(base + "/transcript").text
    monkeypatch.setattr(main, "generate", lambda *a, **k: "[]")
    assert client.post(base + "/translate", json={"language": "ja"}).status_code == 502


def test_study_quiz_uses_known_source_timestamp(lecture, monkeypatch):
    from app import main

    client, base = lecture
    monkeypatch.setattr(main.settings, "llm_base_url", "http://test.invalid")
    monkeypatch.setattr(
        main,
        "generate",
        lambda *a, **k: (
            '[{"question":"x?", "options":["1","2","3","4"],"answer":"1","explanation":"x = 1","timestamp":8001,"source":1}]'
        ),
    )
    data = client.post(base + "/study", json={"kind": "mcqs", "count": 1}).json()
    assert data["content"][0]["timestamp"] == data["sources"][0]["start"]


def test_real_pcm_silence_without_downloading_weights(tmp_path, monkeypatch):
    import wave

    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(32000))
    monkeypatch.setattr(transcription, "get_whisper_model", lambda: None)
    assert transcription.transcribe_audio(str(path)) == ([], None, 1.0)


def test_speaker_labels_use_maximum_overlap(monkeypatch):
    turns = [(SimpleNamespace(start=0, end=2), None, "A"), (SimpleNamespace(start=2, end=8), None, "B")]
    annotation = SimpleNamespace(itertracks=lambda **kwargs: iter(turns))
    monkeypatch.setattr(transcription, "speaker_pipeline", lambda: lambda path: annotation)
    rows = [{"start": 1.5, "end": 7.0}, {"start": 10.0, "end": 11.0}]
    transcription.label_speakers(rows, "unused")
    assert rows[0]["speaker"] == "B"
    assert "speaker" not in rows[1]
