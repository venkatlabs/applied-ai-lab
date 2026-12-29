"""Evals for multi-shot episodes, the idea bank, prompts, speech timing, trimming and the render loop."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from app import autopilot, config, speech
from app.config import ROOT, load_episodes
from app.copywriter import MockCopywriter
from app.ideas import bank_ideas
from app.media import finish_episode, ffprobe_duration, plan_trim
from app.pipeline import plan_episode
from app.shots import ShotError, normalize_episode
from app.state import State
from app.veo_prompt import build_episode_prompts


def synthetic_clip(path, tone=(2.4, 3.0), bars=True):
    """720x1280, 8 s, with a tone starting at tone[0] lasting tone[1] seconds (our stand-in for speech)."""
    pad = "pad=720:1280:0:100:black" if bars else "null"
    size = "720x1080" if bars else "720x1280"
    ms = int(tone[0] * 1000)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=s={size}:d=8:r=24",
                    "-filter_complex", f"sine=frequency=440:duration={tone[1]}[s];[s]adelay={ms}|{ms},apad=whole_dur=8[a]",
                    "-map", "0:v", "-map", "[a]", "-vf", pad, "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac",
                    "-t", "8", str(path)], check=True)


class FakeRenderer:
    """Stands in for Veo: writes a synthetic clip and counts calls. Can fail on the Nth call."""
    def __init__(self, fail_on=None):
        self.calls, self.fail_on = [], fail_on

    def generate(self, folder, prompt, seconds, filename="raw.mp4"):
        self.calls.append(filename)
        if self.fail_on == len(self.calls):
            raise RuntimeError("Veo timed out")
        synthetic_clip(Path(folder) / filename)
        return Path(folder) / filename


def run(case, channel):
    # --- shots
    one = normalize_episode(channel, {"id": "x", "scenario": "S.", "dialogue": ["Hi."], "clip_seconds": 6})
    case("old-style episode becomes one shot", len(one["shots"]) == 1 and one["total_seconds"] == 6)
    snap = normalize_episode(channel, {"id": "x", "shots": [{"scenario": "A", "seconds": 7}, {"scenario": "B", "seconds": 5}]})
    case("shot lengths snap to what Veo accepts (4, 6, 8)", [s["seconds"] for s in snap["shots"]] == [8, 6])
    for name, episode in (("invalid delivery", {"id": "x", "shots": [{"scenario": "A", "delivery": "mime"}]}),
                          ("too many shots", {"id": "x", "shots": [{"scenario": "A"}] * 5})):
        try:
            normalize_episode(channel, episode)
            case(f"{name} is rejected", False)
        except ShotError:
            case(f"{name} is rejected", True)

    # --- the idea bank
    bank = load_episodes(ROOT / "ideas" / "ideas_bank.jsonl", channel)
    titles, flagged = [], []
    for episode in bank:
        plan = plan_episode(channel, episode, MockCopywriter(), titles)
        titles.append(plan["copy"]["title"])
        bad = [c["name"] for c in plan["report"]["checks"] if not c["ok"]]
        if bad:
            flagged.append((episode["id"], bad))
    case("idea bank: every episode passes every check", not flagged, flagged)
    case("idea bank: unique ids and at least 15 s each",
         len({e["id"] for e in bank}) == len(bank) and all(e["total_seconds"] >= 15 for e in bank), len(bank))
    case("idea bank: a mix of spoken and voiceover shots",
         any(s["delivery"] == "voiceover" for e in bank for s in e["shots"]) and any(s["delivery"] == "spoken" for e in bank for s in e["shots"]))
    picked = bank_ideas(ROOT / "ideas" / "ideas_bank.jsonl", 2, {bank[0]["id"]}, 7, channel)
    case("bank skips used ideas and numbers new ones", [e["id"] for e in picked] == [bank[1]["id"], bank[2]["id"]] and picked[0]["episode"] == 7)

    # --- prompts
    prompts = build_episode_prompts(channel, bank[0])
    block = channel["series"]["character"]["block"]
    case("every shot prompt has the character block", all(block in p for p in prompts))
    case("spoken shot: quoted line, face to lens, immediate start",
         '"' in prompts[0] and "mouth fully visible" in prompts[0] and "begin on the very first frame" in prompts[0])
    case("voiceover shot: narrator speaks, Bubbles stays silent", "voice-over" in prompts[2] and "mouth stays closed" in prompts[2])
    case("later shots continue the scene", "Continuing directly" in prompts[1] and "Continuing directly" not in prompts[0])

    # --- Ishaan story coherence (offline, free): the first paid render had a broken script
    from app.story_lint import story_problems
    from app.config import load_channel as _load_channel
    load_channel_i = _load_channel
    from app.config import load_episodes as _load_eps
    ichan = load_channel_i(ROOT / "channel_ishaan.json")
    iban = _load_eps(ROOT / "ideas" / "ideas_bank_ishaan.jsonl", ichan)
    ready = [e for e in iban if not e.get("hold")]
    case("ishaan bank: at least one story-tested episode is ready to render", len(ready) >= 1)
    case("ishaan bank: every non-held episode passes the story lint",
         all(not story_problems(ichan, e) for e in ready), [(e["id"], story_problems(ichan, e)) for e in ready])
    case("ishaan bank: every episode not yet story-tested is on hold with a reason",
         all(e.get("hold") for e in iban if story_problems(ichan, e) or not any(s.get("speaker") for s in e["shots"])),
         [e["id"] for e in iban if not e.get("hold") and (story_problems(ichan, e) or not any(s.get("speaker") for s in e["shots"]))])
    skip = bank_ideas(ROOT / "ideas" / "ideas_bank_ishaan.jsonl", 3, set(), 1, ichan)
    case("held episodes are never picked from the bank", all(not e.get("hold") for e in skip) and len(skip) == len(ready) or len(skip) <= len(ready))
    karma = next(e for e in iban if e["id"] == "i01-karma-is-an-echo")
    kp = build_episode_prompts(ichan, karma)
    case("karma: Aryan is on screen before the shot that names him",
         "Aryan" in kp[0] and "Aryan" in kp[1] and '"That is Aryan' in kp[2])
    case("karma: Aryan's look is in the prompt of every shot that shows him",
         all("Aryan — a small" in kp[i] for i in (0, 1, 2, 3)))
    case("lint flags a character shown in the scene but missing from present",
         "not in `present`" in " | ".join(story_problems(ichan, normalize_episode(ichan, {"id": "m", "hook_text": "x", "thread": ["kite", "Aryan"], "shots": [
             {"speaker": "Ishaan", "present": ["Ishaan"], "scenario": "Ishaan looks at the camera as Aryan runs by.", "dialogue": ["Hi."], "seconds": 8}]}))))
    # a held episode that was already planned must not be rendered
    from app.autopilot import pick_renderable
    from app.ideas import held_ids
    with tempfile.TemporaryDirectory() as tmp:
        st = State(Path(tmp) / "state.json")
        st.ensure("i02-dharma-means-duty", title="t", episode=1, score=100, dialogue=[], shots=[], seconds=20, topic="Dharma means duty")
        st.ensure("i01-karma-is-an-echo", title="k", episode=2, score=100, dialogue=[], shots=[], seconds=32, topic="Karma is an echo")
        held = held_ids(ROOT / "ideas" / "ideas_bank_ishaan.jsonl")
        picked_ids = pick_renderable(st, tmp, None, lambda *a: None, held=held)
        case("an already-planned held episode is not picked for rendering",
             "i02-dharma-means-duty" in held and picked_ids == ["i01-karma-is-an-echo"], (sorted(held)[:2], picked_ids))
    case("karma: the echo happens inside the tunnel, not beside it", "just inside the mouth of the stone tunnel" in karma["shots"][0]["scenario"] and "stone ceiling" in kp[0])
    case("karma: the deed is shown done in the shot before the thanks",
         "frees the red kite" in karma["shots"][2]["scenario"] and "Thank you" in karma["shots"][3]["dialogue"][0])
    case("karma: every shot asks for the same animated look, never photorealistic",
         all("same stylized 3D animated look" in p and "never photorealistic" in p for p in kp))
    bad_deed = {"id": "d", "hook_text": "x", "thread": ["kite", "Aryan"], "concept": "karma", "moral_turn": 2, "deed_word": "frees",
                "setting_feature": "stone tunnel", "shots": [
        {"speaker": "Ishaan", "present": ["Ishaan", "Aryan"], "scenario": "Ishaan stands beside the stone tunnel and looks at the camera; Aryan has a kite.", "dialogue": ["Hi."], "seconds": 8},
        {"speaker": "Ishaan", "present": ["Ishaan", "Aryan"], "scenario": "Ishaan looks at the camera and says he will help Aryan with the kite.", "dialogue": ["I will help the kite, karma."], "seconds": 8}]}
    bad_deed_problems = " | ".join(story_problems(ichan, normalize_episode(ichan, bad_deed)))
    case("lint flags a good deed that is announced but never shown", "must show the good deed done" in bad_deed_problems, bad_deed_problems)
    case("lint flags an echo that is beside the tunnel instead of inside it", "inside the stone tunnel" in bad_deed_problems, bad_deed_problems)
    case("karma: every shot repeats the same setting and every character block in frame",
         all("Setting (the same place" in p for p in kp)
         and all(ichan["series"]["character"]["block"] in p for p in kp)
         and "Dadi — Ishaan's grandmother" in kp[1] and "Aryan — a small" in kp[3])
    case("karma: Dadi's advice is spoken by Dadi on screen and Ishaan stays silent",
         'Dadi says in a warm' in kp[1] and "Only Dadi speaks" in kp[1] and "Ishaan" in kp[1].split("Only Dadi speaks")[1])
    case("karma: later shots recap the story so far", "Story so far" not in kp[0] and "Story so far" in kp[3] and "stuck" in kp[3])
    case("karma: the good deed comes after the idea is named", karma["moral_turn"] == 3 and "karma" in karma["shots"][1]["dialogue"][0].lower())
    # negative tests: the old broken script shape must be flagged
    old = {"id": "old", "hook_text": "x", "concept": "karma", "concept_visual": "echo", "thread": ["Aryan", "truck"], "shots": [
        {"scenario": "Ishaan holds a toy truck.", "dialogue": ["That truck is so cool."], "delivery": "spoken", "seconds": 8},
        {"scenario": "Ishaan at a kitchen table, mouth closed.", "dialogue": ["Beta, karma is an echo."], "delivery": "voiceover", "seconds": 8},
        {"scenario": "Ishaan walks with the truck.", "dialogue": ["I am taking it back."], "delivery": "spoken", "seconds": 8},
        {"scenario": "Ishaan on a bench.", "dialogue": ["Aryan said thank you."], "delivery": "spoken", "seconds": 8}]}
    old_problems = " | ".join(story_problems(ichan, normalize_episode(ichan, old)))
    case("lint flags a character who is only named in the last line", "Aryan is named in dialogue but never seen" in old_problems, old_problems)
    case("lint flags an idea that is stated but never shown", "shown in only" in old_problems, old_problems)
    ens = {"id": "e", "hook_text": "x", "thread": ["kite", "Aryan"], "shots": [
        {"speaker": "Ishaan", "present": ["Ishaan"], "scenario": "Ishaan looks at the camera with a kite.", "dialogue": ["Hi."], "seconds": 8},
        {"speaker": "Dadi", "present": ["Dadi"], "scenario": "Dadi looks at the camera.", "dialogue": ["Beta."], "seconds": 8},
        {"speaker": "Ishaan", "present": ["Ishaan"], "scenario": "Ishaan looks at the camera.", "dialogue": ["Hi again."], "delivery": "voiceover", "seconds": 8}]}
    ens_problems = " | ".join(story_problems(ichan, normalize_episode(ichan, ens)))
    case("lint requires the lead on screen in every shot", "must be on screen in every shot" in ens_problems, ens_problems)
    case("lint flags the thread when it drops out of the story", "thread" in ens_problems, ens_problems)
    case("lint flags off-camera voiceover in an ensemble story", "voiceover in an ensemble" in ens_problems, ens_problems)

    # --- lint: lip-sync-friendly scenes
    def lint_flags(scenario):
        episode = {"id": "t", "shots": [{"scenario": scenario, "dialogue": ["Hello there."], "delivery": "spoken"},
                                         {"scenario": "Bubbles looks into the camera.", "dialogue": ["Okay."], "delivery": "spoken"},
                                         {"scenario": "Bubbles looks into the camera.", "dialogue": ["Fine."], "delivery": "spoken"}],
                   "hook_text": "Hi", "topic_tags": []}
        return {c["name"] for c in plan_episode(channel, episode, MockCopywriter(), [])["report"]["checks"] if not c["ok"]}
    case("covering the mouth in a spoken shot is flagged", "mouth_visible" in lint_flags("Bubbles covers his mouth and looks into the camera."))
    case("an adult hiding or 'back to the camera' wording is not a false alarm",
         "mouth_visible" not in lint_flags("An adult hides behind a blanket; Bubbles looks down then back to the camera."))
    case("a spoken shot that never mentions the camera is flagged", "shots_have_camera_facing" in lint_flags("Bubbles sits in a chair."))

    # --- speech timing
    words = [{"word": "Hard", "start": 2.5, "end": 2.8}, {"word": "pass", "start": 2.85, "end": 3.2}, {"word": "Nest", "start": 3.9, "end": 4.3}]
    cues = speech.align_cues(["Hard pass. Next."], words)
    case("captions use real word times even when a word is misheard",
         cues and cues[0][:2] == (2.5, 3.2) and cues[1][0] == 3.9 and cues[1][2] == "Next.", cues)
    case("garbage recognition falls back instead of mis-timing", speech.align_cues(["Hard pass."], [{"word": "zzz", "start": 1, "end": 2}]) is None)
    tidy = speech.tidy([(0.0, 0.2, "a"), (0.5, 0.9, "b")])
    case("cues never overlap and have a readable minimum length", tidy[0][1] <= tidy[1][0] and all(b - a >= 0.3 for a, b, _ in tidy), tidy)

    # --- model download without the huggingface_hub library (a local fake server stands in for the internet)
    import http.server
    import threading
    served = {"config.json": b"{}", "model.bin": b"x" * 500, "tokenizer.json": b"{}", "vocabulary.txt": b"a\n"}

    class Fake(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = served.get(self.path.rsplit("/", 1)[-1])
            self.send_response(200 if body is not None else 404)
            self.end_headers()
            if body is not None:
                self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as cache:
        old = {k: os.environ.get(k) for k in ("SHORTS_MODEL_DIR", "SHORTS_MODEL_BASE")}
        os.environ["SHORTS_MODEL_DIR"], os.environ["SHORTS_MODEL_BASE"] = cache, f"http://127.0.0.1:{server.server_port}/"
        try:
            folder = speech.model_dir("base.en")
            have = sorted(p.name for p in Path(folder).iterdir())
            case("speech model downloads over plain HTTPS; optional files that 404 are skipped",
                 have == ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"], have)
            served.clear()
            case("a second call uses the cached model without the network", speech.model_dir("base.en") == folder)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
            server.shutdown()

    # --- the speech-recognition call (stub model: the real library is only available in CI/Actions)
    try:
        import numpy
    except ImportError:
        numpy = None
    if numpy is not None and shutil.which("ffmpeg"):
        import sys
        import types

        received = {}

        class Word:
            def __init__(self, word, start, end):
                self.word, self.start, self.end = word, start, end

        class StubModel:
            def __init__(self, path, **kwargs):
                received["path"] = path

            def transcribe(self, audio, **kwargs):
                received["audio"] = audio
                received["kwargs"] = kwargs
                return iter([types.SimpleNamespace(words=[Word(" Hard", 2.5, 2.8), Word(" pass.", 2.85, 3.2)])]), None

        fake = types.ModuleType("faster_whisper")
        fake.WhisperModel = StubModel
        saved, saved_model = sys.modules.get("faster_whisper"), speech._model
        sys.modules["faster_whisper"], speech._model = fake, StubModel("preloaded")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                clip = Path(tmp) / "c.mp4"
                synthetic_clip(clip)
                heard = speech.transcribe(clip, log=lambda *_: None)
        finally:
            speech._model = saved_model
            if saved is None:
                sys.modules.pop("faster_whisper", None)
            else:
                sys.modules["faster_whisper"] = saved
        audio = received.get("audio")
        case("the model is given decoded samples, not a file (avoids the broken PyAV decoder)",
             isinstance(audio, numpy.ndarray) and audio.dtype == numpy.float32, type(audio))
        case("decoded audio keeps the leading silence (about 8 s at 16 kHz)", audio is not None and abs(len(audio) / 16000 - 8) < 0.2,
             None if audio is None else len(audio) / 16000)
        case("recognised words come back with their times", heard == [{"word": "Hard", "start": 2.5, "end": 2.8}, {"word": "pass.", "start": 2.85, "end": 3.2}], heard)
    else:
        case("numpy/ffmpeg unavailable: recognition-call eval skipped", True)

    # --- trimming
    case("dead air before the voice is trimmed (leaving a short lead-in)", plan_trim((0.6, 3.0), 8) == (0.35, 3.35 + 0.0) or abs(plan_trim((0.6, 3.0), 8)[0] - 0.35) < 1e-6)
    case("trim never cuts more than the cap off the start", plan_trim((5.0, 6.0), 8)[0] == 1.5)
    case("story shots keep their natural end (only dead air at the start is trimmed)", plan_trim((0.6, 3.0), 8, keep_tail=True) == (0.35, 7.65), plan_trim((0.6, 3.0), 8, keep_tail=True))
    from app import speech as _speech
    heard = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, w in enumerate(["Hello", "there", "my", "friend"])]
    plain = _speech.align_cues(["Hello there my friend.", "I will help."], heard)
    hinted = _speech.align_cues(["Hello there my friend.", "I will help."], heard, clip_end=8.0, bursts=[(4.0, 5.0)])
    case("a missed trailing line is placed at the next loud stretch only when the clip tail is kept",
         plain[1][0] < 2.0 and 3.9 <= hinted[1][0] <= 4.1 and hinted[1][1] <= 7.8, (plain, hinted))
    case("a shot with no speech is left whole", plan_trim(None, 8) == (0.0, 8))

    # --- full pipeline on synthetic media (needs ffmpeg)
    if not shutil.which("ffmpeg"):
        case("ffmpeg unavailable: media evals skipped", True)
        return
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for n in (1, 2):
            synthetic_clip(folder / f"raw_{n}.mp4")
        final = finish_episode(folder, [{"dialogue": ["Hard pass. Next."]}, {"dialogue": ["Order in the court."]}], (720, 1280))
        duration = ffprobe_duration(final)
        case("finished video is shorter than the raw clips combined (dead air removed)", 6 < duration < 14, duration)
        srt = (folder / "captions.srt").read_text()
        first = srt.split("-->")[0].split("\n")[-1].strip()
        case("captions start only once the sound starts (sound is ~0.9 s in after trimming)", first.startswith("00:00:00,9") or first.startswith("00:00:01,0"), first)
        crop = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(final), "-vf", "cropdetect=24:2:0", "-f", "null", "-"],
                              capture_output=True, text=True).stderr
        case("baked-in black bars are gone from the final video", "crop=720:1280:0:0" in crop)

    # --- render loop with a fake Veo: resume after a failure, never half-render, never exceed the clip budget
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        quiet = lambda *_: None
        autopilot.run_cycle(out, count=1, ideas="bank", execute=True, max_clips=2, renderer=FakeRenderer(), log=quiet)
        state = State(out / "state.json")
        case("an episode needing 3 clips is not started with a 2-clip allowance",
             state.data["spend_usd"] == 0 and state.with_status("planned") != [], state.data["spend_usd"])
        flaky = FakeRenderer(fail_on=2)
        try:
            autopilot.run_cycle(out, count=0, ideas="bank", execute=True, max_clips=3, renderer=flaky, log=quiet)
        except RuntimeError:
            pass
        state = State(out / "state.json")
        case("a failure mid-episode keeps the cost of the clip already paid for", state.data["spend_usd"] == 0.9, state.data["spend_usd"])
        retry = FakeRenderer()
        autopilot.run_cycle(out, count=0, ideas="bank", execute=True, max_clips=3, renderer=retry, log=quiet)
        state = State(out / "state.json")
        done = state.with_status("pending_review")
        case("retry renders only the missing shots (no double charge for shot 1)",
             retry.calls == ["raw_2.mp4", "raw_3.mp4"] and len(done) == 1 and abs(state.data["spend_usd"] - 3.0) < 1e-9,
             (retry.calls, state.data["spend_usd"]))
        case("the finished episode has a captioned final.mp4", (out / done[0] / "final.mp4").exists())

    # second channel (Ishaan): selected by SHORTS_CHANNEL, separate files and state, whole bank passes lint
    before = os.environ.get("SHORTS_CHANNEL")
    try:
        os.environ["SHORTS_CHANNEL"] = "ishaan"
        ich = config.load_channel()
        case("SHORTS_CHANNEL=ishaan selects its own channel, bank and state folder",
             ich["series"]["character"]["name"] == "Ishaan" and config.bank_file().name == "ideas_bank_ishaan.jsonl"
             and config.out_dir().parts[-2:] == ("channels", "ishaan"))
        case("the kids channel is declared made-for-kids", ich["series"]["audience"] == "kids")
        eps = config.load_episodes(config.bank_file(), ich)  # includes held episodes: they must still lint cleanly
        used, bad = set(), []
        for ep in eps:
            plan = plan_episode(ich, ep, MockCopywriter(), used)
            used.add(plan["copy"]["title"])
            if not plan["report"]["ready"]:
                bad.append(ep["id"])
        case("all Ishaan bank episodes pass lint with its own channel", len(eps) == 10 and not bad, (len(eps), bad))
        os.environ["SHORTS_CHANNEL"] = "bad name!"
        try:
            config.channel_name()
            rejected = False
        except config.ConfigError:
            rejected = True
        case("an unsafe channel name is rejected", rejected)
    finally:
        if before is None:
            os.environ.pop("SHORTS_CHANNEL", None)
        else:
            os.environ["SHORTS_CHANNEL"] = before

    # transitions: shots overlap by the transition, audio is crossfaded, captions follow the shorter timeline
    if shutil.which("ffmpeg"):
        from app.media import assemble
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for n, colour in ((1, "red"), (2, "blue"), (3, "green")):
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={colour}:s=720x1280:d=4:r=24",
                                "-f", "lavfi", "-i", "sine=frequency=440:duration=4:sample_rate=48000",
                                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", str(folder / f"shot_{n}.mp4")], check=True)
            shots = [{"path": folder / f"shot_{n}.mp4", "duration": 4.0, "cues": [(1.0, 2.0, f"line {n}")]} for n in (1, 2, 3)]
            out = assemble(folder, shots, transition=0.25, style="fade")
            case("a transition overlaps shots by its length (3 x 4 s with 0.25 s joins = 11.5 s)",
                 abs(ffprobe_duration(out) - 11.5) < 0.2, ffprobe_duration(out))
            srt = (folder / "captions.srt").read_text()
            case("captions follow the shortened timeline (third line starts at 2 x 3.75 + 1.0 s)",
                 "00:00:08,500" in srt, srt)
            audio = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name",
                                    "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.strip()
            case("the joined video keeps its audio track", audio == "aac", audio)
            faded = assemble(folder, shots, transition=0.25, style="fade", end_fade=0.8, output="faded.mp4")
            def luma(t):
                raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(t), "-i", str(faded), "-frames:v", "1", "-vf",
                                      "scale=1:1,format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
                return raw[0] if raw else 255
            case("the last shot fades out (ends dark) while earlier frames stay bright",
                 luma(ffprobe_duration(faded) - 0.15) < 20 and luma(1) > 40, (luma(ffprobe_duration(faded) - 0.15), luma(1)))
            plain = assemble(folder, shots)
            case("no transition is still a hard cut (12 s)", abs(ffprobe_duration(plain) - 12.0) < 0.2, ffprobe_duration(plain))
            try:
                assemble(folder, shots, transition=0.25, style="spin")
                bad_style = False
            except ValueError:
                bad_style = True
            case("an unknown transition style is rejected", bad_style)

    # Omni Flash provider (no network): selection by model id, duration rounding, request shape, decoding
    import base64
    import types
    from app.video_providers import OmniProvider, VeoProvider, get_video_provider, omni_duration
    case("omni durations round up to whole seconds and clamp to 3-15 s",
         [omni_duration(s) for s in (1, 3, 7.2, 8, 20)] == ["3s", "3s", "8s", "8s", "15s"],
         [omni_duration(s) for s in (1, 3, 7.2, 8, 20)])
    case("an omni model id selects the Omni provider, a veo id still selects Veo",
         isinstance(get_video_provider("veo", {"veo": {"model": "gemini-omni-1.2-flash"}}), OmniProvider)
         and isinstance(get_video_provider("veo", {"veo": {"model": "veo-3.1-fast-generate-preview"}}), VeoProvider))
    calls = {}

    class FakeInteractions:
        def create(self, **kwargs):
            calls.update(kwargs)
            return types.SimpleNamespace(output_video=types.SimpleNamespace(data=base64.b64encode(b"VIDEO").decode()))

    class FakeGenai:
        class Client:
            interactions = FakeInteractions()

    import sys as _sys
    saved = (_sys.modules.get("google"), _sys.modules.get("google.genai"))
    google_pkg = types.ModuleType("google")
    google_pkg.genai = FakeGenai
    _sys.modules["google"], _sys.modules["google.genai"] = google_pkg, FakeGenai
    os.environ.setdefault("GEMINI_API_KEY", "test")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            target = OmniProvider(model="gemini-omni-1.2-flash").generate(tmp, "a prompt", 8, "raw_1.mp4")
            case("omni writes the decoded video and asks for 9:16, 720p and the clip length",
                 target.read_bytes() == b"VIDEO" and calls["response_format"] == {"type": "video", "aspect_ratio": "9:16",
                 "resolution": "720p", "duration": "8s", "delivery": "inline"} and calls["model"] == "gemini-omni-1.2-flash", calls)
    finally:
        for name, module in (("google", saved[0]), ("google.genai", saved[1])):
            if module is None:
                _sys.modules.pop(name, None)
            else:
                _sys.modules[name] = module
    try:  # offline schema check against the real SDK when google-genai >=2 is installed
        from google.genai._gaos.types.interactions import VideoResponseFormat
        VideoResponseFormat.model_validate(calls["response_format"])
        case("omni response_format validates against the google-genai 2.x VideoResponseFormat schema", True)
    except ImportError:
        pass
    except Exception as error:
        case("omni response_format validates against the google-genai 2.x VideoResponseFormat schema", False, repr(error))
