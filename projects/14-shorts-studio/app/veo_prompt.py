"""Build the text prompts for Veo 3.x clips, one per shot.

The character block is pasted verbatim into every prompt. That is the only
consistency mechanism text-to-video gives us, so it is checked, not trusted.

Two delivery modes:
  spoken     Bubbles talks to the camera: short line, face to lens, mouth unobstructed (best chance at lip-sync).
  voiceover  an off-camera narrator speaks while Bubbles' mouth stays closed (no lip-sync to get wrong).
"""

PACING = ("Pacing: the action and the sound begin on the very first frame. No pause, no fade-in and "
          "no still pose before something happens.")
CAMERA = ("Camera: vertical 9:16 framing, medium close-up, subject centered in the upper two thirds "
          "of the frame, subtle handheld push-in. The first frame already shows the joke.")


def _speech_lines(channel, shot):
    series = channel["series"]
    character = series["character"]
    lines = shot["dialogue"]
    if not lines:
        return ["No one speaks."]
    if shot["delivery"] == "voiceover":
        narrator = series.get("narrator_voice", "a dry, deadpan adult male voice")
        spoken = [f'{narrator.capitalize()}, speaking off-camera as a voice-over, says: "{line}"' for line in lines]
        spoken.append(f"{character['name']} does not speak and his mouth stays closed.")
        return spoken
    spoken = [f'{character["name"]} says in {character["voice"]}: "{line}"' for line in lines]
    spoken.append(f"{character['name']} looks straight into the camera with his mouth fully visible and speaks "
                  "slowly and clearly in one take; nothing covers his mouth.")
    return spoken


def cast_member(channel, name):
    """(block, voice) for a named character: the lead from series.character, others from series.cast."""
    series = channel["series"]
    lead = series["character"]
    if name == lead["name"]:
        return lead["block"], lead["voice"]
    member = series.get("cast", {}).get(name)
    if not member:
        raise KeyError(f"{name} is not in series.character or series.cast")
    return member["block"], member["voice"]


def _ensemble_prompt(channel, episode, index):
    """A shot with a named on-screen speaker: every character in frame is described, only the speaker talks."""
    series = channel["series"]
    shot = episode["shots"][index]
    speaker, present = shot["speaker"], shot["present"]
    if speaker not in present:
        present = [speaker, *present]
    parts = [f"Character: {cast_member(channel, name)[0]}" for name in present]
    if episode.get("setting"):
        parts.append(f"Setting (the same place in every shot of this story): {episode['setting']}")
    if index:
        recap = " ".join(s["scenario"] for s in episode["shots"][:index])
        parts.append(f"Story so far: {recap}")
        parts.append("Same characters, same outfits and same setting as before; this shot continues the story.")
    parts.append(f"Scene: {shot['scenario']}")
    voice = cast_member(channel, speaker)[1]
    for line in shot["dialogue"]:
        parts.append(f'{speaker} says in {voice}: "{line}"')
    silent = [name for name in present if name != speaker]
    parts.append(f"{speaker} looks toward the camera, mouth fully visible, and speaks slowly and clearly "
                 "in one take; nothing covers the mouth.")
    if silent:
        parts.append(f"Only {speaker} speaks in this shot. Everyone else in frame ({', '.join(silent)}) stays silent with "
                     "mouths closed; no other voice is heard.")
    parts += [PACING, CAMERA, f"Style: {series['style']}. The same stylized 3D animated look as every other shot of this "
              "story: rounded, slightly exaggerated cartoon proportions and painterly textures, never photorealistic "
              "or live-action.", f"Duration: {shot['seconds']} seconds.",
              "Audio: clear voice, natural room tone, no music.",
              "Do not render any text, captions, subtitles, logos or watermarks in the frame."]
    return "\n".join(parts)


def build_shot_prompt(channel, episode, index):
    series = channel["series"]
    shot = episode["shots"][index]
    if shot.get("speaker"):
        return _ensemble_prompt(channel, episode, index)
    scene = shot["scenario"]
    if index and shot.get("scene") == "new":
        scene = f"A new scene in a different place, same character and same outfit. {scene}"
    elif index:
        scene = f"Continuing directly from the previous shot, same place, lighting and outfit. {scene}"
    parts = [
        f"Character: {series['character']['block']}",
        f"Scene: {scene}",
        *_speech_lines(channel, shot),
        PACING,
        CAMERA,
        f"Style: {series['style']}.",
        f"Duration: {shot['seconds']} seconds.",
        "Audio: clear voice, natural room tone, no music.",
        "Do not render any text, captions, subtitles, logos or watermarks in the frame.",
    ]
    return "\n".join(parts)


def build_episode_prompts(channel, episode):
    return [build_shot_prompt(channel, episode, i) for i in range(len(episode["shots"]))]


def build_veo_prompt(channel, episode):
    """First shot's prompt (kept for single-shot callers)."""
    return build_shot_prompt(channel, episode, 0)


def character_block_intact(channel, prompt):
    return channel["series"]["character"]["block"] in prompt
