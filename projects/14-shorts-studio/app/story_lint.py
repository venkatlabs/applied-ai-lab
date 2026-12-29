"""Offline story-coherence checks for multi-character episodes. Costs nothing; run before any paid render.

Each failure is something that went wrong in the first Ishaan render: a character mentioned for the first time
in the last line, a grown-up's lines spoken by the child, or a moral that is told rather than shown.
Episodes without `speaker` shots (the older single-voice format) only get the checks that apply to them.
"""
import re


def _mentions(text, name):
    return re.search(rf"\b{re.escape(name)}\b", text, re.I) is not None


def story_problems(channel, episode):
    series = channel["series"]
    lead = series["character"]["name"]
    cast = {lead, *series.get("cast", {})}
    shots = episode["shots"]
    problems = []
    ensemble = any(s.get("speaker") for s in shots)

    for number, shot in enumerate(shots, 1):
        if shot["delivery"] == "voiceover" and ensemble:
            problems.append(f"shot {number}: off-camera voiceover in an ensemble story; the model may voice it as the child. Put the speaker on screen.")
        if shot.get("speaker"):
            if shot["speaker"] not in cast:
                problems.append(f"shot {number}: speaker {shot['speaker']} is not in series.character or series.cast")
            for name in shot["present"]:
                if name not in cast:
                    problems.append(f"shot {number}: {name} is not in series.character or series.cast")
            if lead not in shot["present"]:
                problems.append(f"shot {number}: {lead} must be on screen in every shot")
            for name in cast - {lead}:  # anyone the scene shows needs their look in that shot's prompt
                if name not in shot["present"] and _mentions(shot["scenario"], name):
                    problems.append(f"shot {number}: {name} is in the scene but not in `present`, so the prompt has no description of them")
            if len(shot["dialogue"]) > 1:
                problems.append(f"shot {number}: more than one line; one speaker per shot")

    # Anyone named in dialogue must already be on screen in an earlier shot (introduced, not sprung on the viewer).
    for number, shot in enumerate(shots, 1):
        said = " ".join(shot["dialogue"])
        for name in cast - {lead}:
            if _mentions(said, name):
                earlier = [s for s in shots[:number] if name in s.get("present", []) or _mentions(s["scenario"], name)]
                if not earlier:
                    problems.append(f"shot {number}: {name} is named in dialogue but never seen on screen by then")
    # A cast member who speaks must not first appear in the final shot.
    for name in cast - {lead}:
        first = next((n for n, s in enumerate(shots, 1) if name in s.get("present", []) or _mentions(s["scenario"], name)), None)
        if first == len(shots) and len(shots) > 2:
            problems.append(f"{name} first appears in the last shot")

    # The story thread (props and people the plot depends on) has to run through most shots.
    thread = episode.get("thread") or []
    if ensemble and len(thread) < 2:
        problems.append("episode needs `thread`: the prop(s) and character(s) the plot depends on")
    for token in thread:
        hits = [n for n, s in enumerate(shots, 1) if _mentions(s["scenario"] + " " + " ".join(s["dialogue"]), token)]
        if len(hits) < min(3, len(shots)):
            problems.append(f"thread '{token}' appears in only {len(hits)} shot(s); it must run through the story")

    # The idea has to be shown as cause and effect, not only stated.
    concept = episode.get("concept")
    if concept:
        said = [n for n, s in enumerate(shots, 1) if _mentions(" ".join(s["dialogue"]), concept)]
        shown = [n for n, s in enumerate(shots, 1) if _mentions(s["scenario"], concept) or _mentions(s["scenario"], episode.get("concept_visual", concept))]
        if not said:
            problems.append(f"the idea '{concept}' is never said")
        if len(shown) < 2:
            problems.append(f"the idea '{concept}' (or its visual) is shown in only {len(shown)} shot(s); it should be dramatised before and after it is named")
    if episode.get("moral_turn"):  # the shot where the good deed is done must come after the idea is named
        turn = episode["moral_turn"]
        stated = next((n for n, s in enumerate(shots, 1) if concept and _mentions(" ".join(s["dialogue"]), concept)), None)
        if stated and turn <= stated:
            problems.append(f"the good deed (shot {turn}) must come after the idea is stated (shot {stated})")
    deed_word = episode.get("deed_word")
    if deed_word and episode.get("moral_turn"):  # the good deed must be seen completed, not only announced
        turn = episode["moral_turn"]
        if not _mentions(shots[turn - 1]["scenario"], deed_word):
            problems.append(f"shot {turn} must show the good deed done (scenario should contain '{deed_word}'), not only announce it")
    if episode.get("setting_feature"):  # e.g. an echo that must happen inside the tunnel
        inside = episode["setting_feature"]
        if not re.search(rf"\b(?:inside|in) (?:the )?(?:mouth of )?(?:the )?{re.escape(inside)}", shots[0]["scenario"], re.I):
            problems.append(f"shot 1 must put the action inside the {inside}")
    return problems
