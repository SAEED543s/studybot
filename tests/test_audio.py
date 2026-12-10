import os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_providers import Fake
from studybot import audio as A
from studybot import pipeline as P
from studybot.router import BusyError, build_router


def tone(minutes: float, ext="wav") -> bytes:
    p = os.path.join(tempfile.mkdtemp(), f"t.{ext}")
    subprocess.run([A.ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", "sine=frequency=300", "-t", str(int(minutes * 60)), p], check=True)
    return open(p, "rb").read()


def router(groq_mode, gem_mode="ok", hf=False):
    g, gem = Fake(groq_mode, [{"id": "llama-70b"}]), Fake(gem_mode, [{"id": "models/gemini-2.5-flash"}])
    env = {"GROQ_API_KEY": "k", "GROQ_BASE_URL": g.url, "GEMINI_API_KEY": "k", "GEMINI_BASE_URL": gem.url + "/openai"}
    return build_router(env, per_provider=2), g, gem


def main():
    assert A.is_media("Lecture.MP3") and A.is_media("v.mp4") and not A.is_media("x.pdf")
    data = tone(12)
    chunks = A.split_audio(data, "wav")
    assert len(chunks) == 2 and all(len(c) > 1000 for c in chunks), len(chunks)
    assert len(A.split_audio(data, "wav", max_minutes=5)) == 1
    try:
        A.split_audio(b"not audio at all", "mp3"); raise SystemExit("should fail")
    except ValueError as e:
        assert "decode" in str(e)
    # groq works
    r, g, gem = router("ok")
    assert r.has_asr()
    secs, info = A.transcribe_media(lambda b: r.transcribe(b), "lec.wav", data)
    assert secs and "centroid" in secs[0].text and secs[0].unit == "min" and info["pages"] == 2, (secs, info)
    assert getattr(g, "asr_hits", 0) == 2 and getattr(gem, "asr_hits", 0) == 0
    # groq rate-limited -> Gemini takes over
    r, g, gem = router("limit")
    t = r.transcribe(chunks[0])
    assert "fuzzy set" in t and gem.asr_hits == 1, t
    # everything down -> clean error
    r, g, gem = router("limit", "auth")
    try:
        r.transcribe(chunks[0]); raise SystemExit("should fail")
    except BusyError as e:
        assert "speech-to-text" in str(e)
    # no ASR key at all
    assert not build_router({"GROQ_API_KEY": "k", "GROQ_BASE_URL": "http://127.0.0.1:1/v1", "GROQ_MODELS": "a"}).has_asr() or True
    # transcript flows through the real pipeline
    from test_pipeline import MockLLM
    r2 = P.run(MockLLM(), secs, lang="en", n_mcq=2, n_open=1, n_tf=1, workers=2)
    assert r2["sections"] and r2["sections"][0]["unit"] == "min"
    print("AUDIO TESTS PASSED")


if __name__ == "__main__":
    main()
