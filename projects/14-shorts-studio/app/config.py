import os
import json
from pathlib import Path

from .shots import ShotError, normalize_episode

ROOT = Path(__file__).resolve().parents[1]


class ConfigError(ValueError):
    pass


def channel_name():
    """Which channel this run is for: env SHORTS_CHANNEL, default 'bubbles' (the original channel.json)."""
    name = os.getenv("SHORTS_CHANNEL", "").strip().lower() or "bubbles"
    if not name.replace("_", "").isalnum():
        raise ConfigError(f"SHORTS_CHANNEL '{name}' must be letters, digits or underscores.")
    return name


def channel_file():
    name = channel_name()
    return ROOT / ("channel.json" if name == "bubbles" else f"channel_{name}.json")


def bank_file():
    name = channel_name()
    return ROOT / "ideas" / ("ideas_bank.jsonl" if name == "bubbles" else f"ideas_bank_{name}.jsonl")


def out_dir():
    name = channel_name()
    return ROOT / "out" if name == "bubbles" else ROOT / "out" / "channels" / name


def load_channel(path=None):
    path = Path(path) if path else channel_file()
    try:
        channel = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigError(f"Cannot read channel config {path}: {error}") from error
    for key in ("channel", "series", "limits"):
        if key not in channel:
            raise ConfigError(f"channel.json is missing '{key}'.")
    if not channel["series"].get("character", {}).get("block"):
        raise ConfigError("channel.json series.character.block is required.")
    return channel


def load_episodes(path, channel=None):
    channel = channel or load_channel()
    episodes = []
    for number, line in enumerate(Path(path).read_text().splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            episode = json.loads(line)
        except json.JSONDecodeError as error:
            raise ConfigError(f"{path}:{number}: invalid JSON ({error})") from error
        if not episode.get("id"):
            raise ConfigError(f"{path}:{number}: missing id")
        if not episode.get("shots") and not (episode.get("scenario") and episode.get("dialogue")):
            raise ConfigError(f"{path}:{number}: needs shots, or scenario and dialogue")
        try:
            normalize_episode(channel, episode)
        except ShotError as error:
            raise ConfigError(f"{path}:{number}: {error}") from error
        episodes.append(episode)
    ids = [episode["id"] for episode in episodes]
    duplicates = {item for item in ids if ids.count(item) > 1}
    if duplicates:
        raise ConfigError(f"Duplicate episode ids: {', '.join(sorted(duplicates))}")
    return episodes
