import contextvars
import hashlib
import html
import io
import json
import os
import re
import struct
import shutil
import uuid
from collections import deque, OrderedDict
from functools import wraps
from pathlib import Path
from urllib.parse import quote
import threading
import time
import tempfile
import wave
from typing import Any

import gradio as gr
import numpy as np
import requests

from modules import shared

# Strip fenced Markdown code blocks (including an unfinished block).
CODE_BLOCK_RE = re.compile(
    r"^[ \t]*(?P<fence>(?P<marker>`|~)(?P=marker){2,})[^\n]*(?:\n|$)"
    r"[\s\S]*?(?:^[ \t]*(?P=fence)(?P=marker)*[ \t]*\r?(?:\n|$)|\Z)",
    re.MULTILINE,
)

# Match "..." or “...” dialogue quotes
QUOTE_PAIR_RE = re.compile(r'"([^"]+)"|“([^”]+)”|「([^」]+)」|『([^』]+)』|＂([^＂]+)＂')
ANY_QUOTE_RE = re.compile(r'["“”「」『』＂]')
CLEANUP_RE = re.compile(r"[*_`~]+")
JOB_MARKER_RE = re.compile(r'<div class="chatterbox-job" id="cb-job-([0-9a-f]{32})"(?: data-speaker="([^"]*)")?(?: data-ready-url="[^"]*")?></div>')
EXISTING_PLAYER_RE = re.compile(r'<div class="chatterbox-player"[\s\S]*$', re.MULTILINE)
ESCAPED_JOB_RE = re.compile(r'&lt;div class=(?:&quot;|&#34;|")chatterbox-job(?:&quot;|&#34;|") id=(?:&quot;|&#34;|")cb-job-[0-9a-f]{32}(?:&quot;|&#34;|")(?: data-speaker=.*?)?(?: data-ready-url=.*?)?&gt;&lt;/div&gt;')
ESCAPED_PLAYER_RE = re.compile(r'&lt;div class=(?:&quot;|&#34;|")chatterbox-player(?:&quot;|&#34;|")[\s\S]*$')

EXTENSION_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(EXTENSION_DIR, "settings.json")

_AUDIO_CACHE: OrderedDict[str, bytes] = OrderedDict()
_MAX_CACHE = 64
_MAX_CACHE_BYTES = 64 * 1024 * 1024
_MAX_CHUNK_CHARS = 250
_TEMPERATURES = {"multilingual": 0.8, "turbo": 0.95, "nano": 1.25}
_VOICE_DEFAULTS = {"narrator_ref_audio": "Narrator.wav", "quotes_ref_audio": "Speaker.wav"}
_reference_files = []
_EXAGGERATION = 1.5
_SETTINGS_LOCK = threading.Lock()


# Only these curated emoji produce sounds. Unknown emoji are always removed.
# Variation selectors and skin tones do not change the sound of a known base.
EMOJI_SFX_GROUPS = {
    "clear throat": "🫡 🙋 🙋‍♀️ 🙋‍♂️ 🤓 🧐 🤔 😐 😶‍🌫️",
    "sigh": "😌 😮‍💨 😔 😞 😟 😕 😒 😓 😪 😴 🥱 🫠 🥀 🍂 🌙 ☁️ 🌧️ 💤 🛌 🧘 🧘‍♀️ 🧘‍♂️ 🫩",
    "shush": "🤫 🤐 🤏 🙊 🔇 🥷 🕵️ 🕵️‍♀️ 🕵️‍♂️",
    "cough": "😷 🤒 🤢 🤮 🥴 🫁 💨 🦠 🩹",
    "groan": "😬 😑 🙄 😵‍💫 😩 😫 😣 😖 😤 😠 😡 🤬 😾 🤦 🤦‍♀️ 🤦‍♂️ 🙇 🙇‍♀️ 🙇‍♂️ 🥵 🥶 💢 🫨",
    "sniff": "😥 😿 🤧 🥺 😢 😭 🥹 💧 💦 💔 🫂 🥲",
    "gasp": "😳 😶 🫢 🫣 😯 😵 🙀 😰 😮 😲 😱 😨 😧 😦 🤯 🤩 😍 🎉 🎊 💥 ⚡ 🔥 👀 ❗ ‼️ ⁉️ ❓",
    "chuckle": "🤭 😅 😁 ✨ 💕 💖 💗 💓 💞 💝 💘 💟 💌 ❤ 🩷 🩵 💙 💜 💚 💛 🧡 🤍 🤎 🖤 🩶 💋 😘 😚 😙 😗 🥰 😊 ☺️ 🙂 😉 😏 😋 😛 😜 🤪 🫶 🫰 🤗 😇 😻 😽 🐱 🐈 🐈‍⬛ 🐾 🦊 🐰 🐇 🧸 🎀 🌸 🌷 🌹 🌺 🌻 🌼 💐 🪻 🍓 🍒 🧁 🍬 🍭 🍫 ☕ 🫖 👑 💎 🪄 🦄 🧚 🧚‍♀️ 🧚‍♂️ 🪷 🌈 ⭐ 🌟 💫 🥳 👋 🙌 🤝 👍 🥂 🍷 🎶 🎵 🎼 😈 😼 💃 🕺 👯 👯‍♀️ 👯‍♂️ 🙈 🙉 🐻 🐶 🦋 🐣 🐥 🐹 🐼 🐨 🐬 🦢 🦌 🐿️ 🐝 🐞 🐙 🧜‍♀️ 🧜‍♂️ 🧝‍♀️ 🧝‍♂️ ♥",
    "laugh": "😂 🤣 😆 😹 😄 😀 😃 🤡 😝 😸 💀 ☠️",
}

_EMOJI_BASE = (r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u231A-\u231B\u23E9-\u23F3"
               r"\u23F8-\u23FA\u2194-\u2199\u21A9-\u21AA\u25AA-\u25AB\u25B6\u25C0"
               r"\u25FB-\u25FE\u2934-\u2935\u2B05-\u2B07\u2B1B-\u2B1C\u2B50\u2B55"
               r"\u00A9\u00AE\u203C\u2049\u2122\u2139\u24C2\u3030\u303D\u3297\u3299]")
_EMOJI_ATOM = _EMOJI_BASE + r"[\ufe0e\ufe0f]?[\U0001F3FB-\U0001F3FF]?"
_EMOJI_RE = re.compile(
    r"[#*0-9][\ufe0e\ufe0f]?\u20e3|[\U0001F1E6-\U0001F1FF]{2}|"
    + _EMOJI_ATOM + r"(?:\u200d" + _EMOJI_ATOM + r")*[\U000E0020-\U000E007F]*"
    + r"|[\ufe0e\ufe0f\u20e3\u200d\U0001F3FB-\U0001F3FF\U000E0020-\U000E007F]"
)


def _emoji_key(value):
    return re.sub(r"[\ufe0e\ufe0f\U0001F3FB-\U0001F3FF]", "", value)

EMOJI_SFX = {
    _emoji_key(emoji): f"[{effect}]"
    for effect, emojis in EMOJI_SFX_GROUPS.items()
    for emoji in emojis.split()
}

_SFX_TAG_RE = re.compile(
    r"\[(?:" + "|".join(re.escape(effect) for effect in EMOJI_SFX_GROUPS) + r")\]",
    re.IGNORECASE,
)


_REPEATED_SFX_RE = re.compile(r"(" + _SFX_TAG_RE.pattern + r")(?:\s*\1)+", re.IGNORECASE)


def _dedupe_sfx(text):
    # A run of equivalent emoji (or tags) should make one sound.
    return _REPEATED_SFX_RE.sub(r"\1", text)


def _replace_emoji(text, enabled):
    def replace(match):
        effect = EMOJI_SFX.get(_emoji_key(match.group())) if enabled else None
        return f" {effect} " if effect else ""
    return _EMOJI_RE.sub(replace, text)


def _default_settings() -> dict[str, Any]:
    return {
        "enabled": False,
        "emoji_sfx": True,
        "api_url": "http://127.0.0.1:7000",
        **_VOICE_DEFAULTS,
        "characters": {},
        "playback_speed": 1.25,
    }


def _load_saved_settings() -> dict[str, Any]:
    base = _default_settings()
    if not os.path.isfile(SETTINGS_FILE):
        return base
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            base.update({k: loaded[k] for k in base if k in loaded})
    except Exception as exc:
        print(f"[Chatterbox] Failed to load settings.json: {exc}")
    if not isinstance(base["characters"], dict):
        base["characters"] = {}
    base["playback_speed"] = _playback_speed(base["playback_speed"])
    return base

def _playback_speed(value):
    try: return max(0.5, min(2.0, float(value)))
    except (TypeError, ValueError): return 1.25

def _save_settings(params: dict[str, Any]) -> bool:
    temp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=EXTENSION_DIR, delete=False) as f:
            temp = Path(f.name)
            json.dump(params, f, indent=2, ensure_ascii=False)
        os.replace(temp, SETTINGS_FILE)
        return True
    except OSError as exc:
        print(f"[Chatterbox] Failed to save settings.json: {exc}")
        return False
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def _character_key(character):
    if isinstance(character, str) and character.strip().lower() not in ("", "none"):
        # Roleplay Simulator uses MOBS/<card ID> for its internal roster.
        # Chatterbox settings use plain character card IDs (e.g. Ogre).
        return character[5:] if character.startswith("MOBS/") else character
    return None


def _state_character(state=None):
    # Prefer the actual character card ID supplied by Oobabooga, even if its
    # displayed name (name2) differs. Older integrations may use "character".
    for source in (state, getattr(shared, "persistent_interface_state", None),
                   getattr(shared, "settings", None)):
        if isinstance(source, dict):
            for key in ("character_menu", "character"):
                if source.get(key) is not None:
                    return source[key]
    return None


def _voices(params, character):
    character = _character_key(character)
    saved = params["characters"].get(character)
    if not isinstance(saved, dict):
        saved = {}
    voices = {}
    for key, default in _VOICE_DEFAULTS.items():
        value = next((v for v in (saved.get(key),params.get(key),default) if isinstance(v,str) and v.strip()),default)
        if value == default and value not in _reference_files:
            stem = Path(default).stem.casefold()
            value = next((f for f in _reference_files if Path(f).stem.casefold() == stem), default)
        voices[key] = value
    return voices


def _remember_character(character):
    """Called under the settings lock. Create a profile on first selection."""
    params = shared.chatterbox_params
    key = _character_key(character)
    voices = _voices(params, key)
    if key and params["characters"].get(key) != voices:
        params["characters"][key] = voices
        _save_settings(params)
    return voices


def _save_voice_locked(character, role, value):
    # Both UIs use the same atomic writer and live settings. Do not publish a
    # change in memory if writing settings.json failed.
    params = shared.chatterbox_params
    key = _character_key(character)
    voices = _voices(params, key)
    voices[role] = value
    updated = dict(params)
    if key:
        updated["characters"] = dict(params["characters"])
        saved = updated["characters"].get(key)
        updated["characters"][key] = {**(saved if isinstance(saved,dict) else {}), **voices}
    else:
        updated.update(voices)
    if not _save_settings(updated):
        return False
    shared.chatterbox_params = updated
    return True


def _save_voice(character, role, value):
    with _SETTINGS_LOCK:
        return _save_voice_locked(character, role, value)


def _roster_voice_snapshot(characters):
    """Public, optional Roleplay Simulator bridge. Never probes the API."""
    with _SETTINGS_LOCK:
        params = getattr(shared,"chatterbox_params",None)
        if not params or not _connection_ok(params.get("api_url")):
            return None
        return {"voices":list(dict.fromkeys(v for v in _reference_files if isinstance(v,str) and v)),
                "speakers":{name:_voices(params,name)["quotes_ref_audio"] for name in characters}}


def _save_roster_voice(character, value):
    with _SETTINGS_LOCK:
        params = getattr(shared,"chatterbox_params",None)
        if not params or not _connection_ok(params.get("api_url")) or not _character_key(character):
            return False
        if not isinstance(value,str) or not value or value not in _reference_files:
            return False
        return _save_voice_locked(character,"quotes_ref_audio",value)


def _job_params(character):
    params = dict(shared.chatterbox_params)
    params.update(_voices(params, character))
    del params["characters"]
    return params


def _normalize_url(api_url: str) -> str:
    return (api_url or "http://127.0.0.1:7000").strip().rstrip("/")


class ConnectionUnavailable(RuntimeError):
    pass


def _fetch_reference_files(api_url: str):
    """A valid empty voice list is still a successful connection."""
    base = _normalize_url(api_url)
    try:
        resp = requests.get(f"{base}/get_reference_files", timeout=5)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            raise ValueError("Unexpected voice list response")
        return True, [value for value in data if isinstance(value,str) and value], ""
    except Exception as exc:
        return False, [], str(exc)[:250]


def _detect_api_model_language(api_url: str) -> tuple[str, str]:
    """Read the unified API's active model and launch-selected language."""
    base = _normalize_url(api_url)
    try:
        resp = requests.get(f"{base}/", timeout=3)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            return "unknown", "en"
        model = "unknown"
        for label in (data.get("model"), data.get("name")):
            words = re.findall(r"[a-z]+", str(label or "").lower())
            model = next((m for m in ("multilingual", "nano", "turbo") if m in words), "unknown")
            if model != "unknown":
                break
        language = data.get("language")
        if model == "multilingual" and isinstance(language, str):
            language = language.strip().lower()
            if re.fullmatch(r"[a-z]{2}", language):
                return model, language
        return model, "en"
    except requests.exceptions.ConnectionError as exc:
        raise ConnectionUnavailable() from exc
    except Exception:
        # Older APIs may not expose GET /. Keep them usable in English.
        return "unknown", "en"


def _strip_existing_players(text: str) -> str:
    return ESCAPED_JOB_RE.sub("", JOB_MARKER_RE.sub("", ESCAPED_PLAYER_RE.sub("", EXISTING_PLAYER_RE.sub("", text or "")))).rstrip()


def _clean_model_history(history):
    # Never put player markup, queue labels or audio IDs in the LLM's history.
    # Keep the visible history intact for playback and exact message association.
    if not isinstance(history, dict) or not isinstance(history.get("internal"), list):
        return history
    internal = history["internal"]
    cleaned = list(internal)
    for i, row in enumerate(internal):
        if isinstance(row, (list, tuple)) and len(row) >= 2 and isinstance(row[1], str):
            text = _strip_existing_players(row[1])
            if text != row[1].rstrip():
                cleaned[i] = [row[0], text, *row[2:]]
    return dict(history, internal=cleaned) if cleaned != internal else history


def state_modifier(state):
    if isinstance(state, dict) and "history" in state:
        cleaned = _clean_model_history(state["history"])
        if cleaned is not state["history"]:
            return dict(state, history=cleaned)
    return state


def _strip_reasoning(text: str) -> str:
    text = html.unescape(text)
    # Some templates prefill the opening thought marker, so the returned
    # completion can begin with thought text and contain only a closing tag.
    for tag in ("think", "thought", "seed:think", "reasoning", "analysis"):
        opening = rf"<{tag}\s*>"
        closing = rf"</{tag}\s*>"
        text = re.sub(opening + r".*?(?:" + closing + r"|\Z)", "", text,
                      flags=re.DOTALL | re.IGNORECASE)
        orphan = list(re.finditer(closing, text, flags=re.IGNORECASE))
        if orphan:
            text = text[orphan[-1].end():]

    # Gemma-style <|channel>thought ... <channel|> and Harmony-style
    # <|channel|>analysis<|message|>...<|end|> / final channels.
    channel = r"<\|channel\|?>"
    close = r"(?:<channel\|>|<\|end\|>|<\|return\|>|<\|eot_id\|>)"
    markers = re.compile(channel + r"\s*(?:(analysis|thought|thinking|reasoning|commentary|final|assistant)\b)?", re.I)
    matches = list(markers.finditer(text))
    if matches:
        # An explicit final channel is authoritative, including when the
        # analysis opener was prefilled and omitted from the generated text.
        first_final = next((i for i, m in enumerate(matches)
                            if (m[1] or "").casefold() in ("final", "assistant")), None)
        if first_final is not None:
            matches = matches[first_final:]
            parts = []
        else:
            parts = [text[:matches[0].start()]]
        for i, match in enumerate(matches):
            limit = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[match.end():limit]
            finish = re.search(close, body, re.I)
            content = body[:finish.start()] if finish else body
            if (match[1] or "").casefold() in ("final", "assistant"):
                parts.append(content)
            if finish:
                parts.append(body[finish.end():])
        text = "".join(parts)
    # Closing-only Gemma thought marker (opening token was prefixed by host).
    if re.search(r"<channel\|>", text, re.I):
        text = re.split(r"<channel\|>", text, flags=re.I)[-1]
    text = re.sub(r"<\|start\|>\s*assistant\b", "", text, flags=re.I)
    text = re.sub(r"<\|(?:start|message|end|return|eot_id)\|>", "", text, flags=re.I)
    return text.strip()


def _clean_spoken(text: str, emoji_sfx=True) -> str:
    cleaned = CLEANUP_RE.sub("", _replace_emoji(text or "", emoji_sfx))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return _dedupe_sfx(cleaned)


def _extract_ordered_chunks(
    text: str,
    emoji_sfx: bool = True,
    narrator_only: bool = False,
) -> list[tuple[str, str]] | None:
    working = _strip_existing_players(html.unescape(text or ""))
    working = CODE_BLOCK_RE.sub("\n", working)

    working = _strip_reasoning(working)
    # Normalize markdown emphasis around quotes, e.g. *"Hello"* -> "Hello"
    working = re.sub(r'[*_~]+("[^"]+"|“[^”]+”)[*_~]+', r"\1", working)

    if narrator_only:
        # Resolved combat prose is explicitly narration, even if the model
        # happens to include a stray quotation mark or emoji effect.
        spoken = _clean_spoken(ANY_QUOTE_RE.sub("",working),emoji_sfx)
        return [("narrator",spoken)] if spoken else []

    # Wait until quotes are balanced so mid-stream partial quotes aren't misread
    if len(ANY_QUOTE_RE.findall(working)) % 2 != 0:
        return None

    chunks: list[tuple[str, str]] = []
    previous_external_sfx = False

    def emit(role, spoken, *, external_sfx=False):
        nonlocal previous_external_sfx
        if not spoken:
            return
        # Combine an adjacent emoji effect with dialogue when possible, rather
        # than synthesizing an extra isolated clip. Preserve chronological order.
        if (role == "quotes" and chunks and chunks[-1][0] == "quotes"
                and (external_sfx or previous_external_sfx)):
            chunks[-1] = ("quotes", _dedupe_sfx(chunks[-1][1] + " " + spoken))
        else:
            chunks.append((role, spoken))
        previous_external_sfx = external_sfx

    def narration(segment):
        if not emoji_sfx:
            emit("narrator", _clean_spoken(segment, False))
            return

        # Only generated emoji effects switch voices. Keep any literal SFX
        # markup and normal narration in their original voice.
        effects = [(m, EMOJI_SFX.get(_emoji_key(m.group())))
                   for m in _EMOJI_RE.finditer(segment)]
        effects = [(m, tag) for m, tag in effects if tag]
        if not effects:
            emit("narrator", _clean_spoken(segment, False))
            return

        cursor = 0
        for match, tag in effects:
            spoken = _clean_spoken(segment[cursor:match.start()], False)
            # Avoid punctuation-only TTS requests at an emoji boundary.
            if any(c.isalnum() for c in spoken):
                emit("narrator", spoken)
            emit("quotes", tag, external_sfx=True)
            cursor = match.end()
        spoken = _clean_spoken(segment[cursor:], False)
        if any(c.isalnum() for c in spoken):
            emit("narrator", spoken)

    pos = 0
    for match in QUOTE_PAIR_RE.finditer(working):
        start, end = match.span()
        if start > pos:
            narration(working[pos:start])

        inner_quote = next(group for group in match.groups() if group is not None)
        emit("quotes", _clean_spoken(inner_quote, emoji_sfx))
        pos = end

    if pos < len(working):
        narration(working[pos:])

    return chunks


def _synthesize_audio(
    spoken_text: str,
    api_url: str,
    reference_audio: str,
    seed: int,
    language: str | None,
    temperature: float,
) -> bytes:
    base = _normalize_url(api_url)
    payload = {
        "text": spoken_text,
        "voice_mode": "clone",
        "reference_audio_filename": reference_audio,
        "temperature": temperature,
        "exaggeration": _EXAGGERATION,
        "seed": int(seed),
        "split_text": False,
        "output_format": "wav",
    }
    if language is not None:
        payload["language"] = language
    try:
        resp = requests.post(f"{base}/tts", json=payload, timeout=120)
        resp.raise_for_status()
        return resp.content
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError) as exc:
        raise ConnectionUnavailable(str(exc)) from exc
    except requests.exceptions.HTTPError as exc:
        if exc.response is not None and exc.response.status_code in (502, 503, 504):
            raise ConnectionUnavailable(str(exc)) from exc
        raise


def _decode_wav_to_pcm16(wav_bytes):
    if len(wav_bytes)<44 or wav_bytes[:4]!=b"RIFF" or wav_bytes[8:12]!=b"WAVE":
        raise ValueError("Invalid RIFF/WAVE header")
    fmt=data=None
    offset=12
    while offset+8<=len(wav_bytes):
        tag,size=struct.unpack_from("<4sI",wav_bytes,offset)
        offset+=8
        chunk=wav_bytes[offset:offset+size]
        if tag==b"fmt " and len(chunk)>=16: fmt=struct.unpack_from("<HHIIHH",chunk)
        elif tag==b"data": data=chunk
        offset+=size+(size&1)
    if fmt is None or data is None: raise ValueError("Missing fmt or data chunk in WAV")
    kind,channels,rate,_,_,bits=fmt
    if kind==1 and bits==16: return channels,rate,data
    if kind==1 and bits==8: samples=(np.frombuffer(data,dtype=np.uint8).astype(np.int16)-128)<<8
    elif kind==1 and bits==24:
        b=np.frombuffer(data[:len(data)//3*3],dtype=np.uint8).reshape(-1,3).astype(np.int32)
        samples=((b[:,0]|b[:,1]<<8|b[:,2]<<16)<<8)>>16
    elif kind==1 and bits==32: samples=np.frombuffer(data[:len(data)//4*4],dtype="<i4")>>16
    elif kind==3 and bits==32:
        f=np.frombuffer(data[:len(data)//4*4],dtype="<f4").astype(np.float64)
        samples=np.clip(np.nan_to_num(f,nan=1.0),-1,1)*32767
    else: raise ValueError(f"Unsupported WAV format {kind}/{bits}")
    return channels,rate,samples.astype("<i2").tobytes()


def _stitch_wav_chunks(wav_list: list[bytes]) -> bytes:
    """Decode WAV chunks (PCM or IEEE float), normalize to 16-bit PCM, and stitch into one WAV."""
    if not wav_list:
        return b""

    target_params = None
    combined_pcm = bytearray()

    for wav_bytes in wav_list:
        nchannels, framerate, pcm16 = _decode_wav_to_pcm16(wav_bytes)
        if not pcm16 or nchannels < 1 or framerate < 1 or len(pcm16) % (2 * nchannels):
            raise ValueError("Empty or incomplete WAV chunk")
        cur_params = (nchannels, framerate)
        if target_params is None:
            target_params = cur_params
        elif cur_params != target_params:
            raise ValueError("Narration and dialogue must have matching WAV sample rates and channels")
        combined_pcm.extend(pcm16)

    nchannels, framerate = target_params
    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as out_wf:
        out_wf.setnchannels(nchannels)
        out_wf.setsampwidth(2)
        out_wf.setframerate(framerate)
        out_wf.writeframes(bytes(combined_pcm))
    return out_buf.getvalue()


# The output hook only enqueues. A single daemon owns synthesis and never
# touches shared chat history or Gradio's generation lock.
_QUEUE_LOCK = threading.Condition()
_JOBS = deque()
_RESULTS = OrderedDict()
_CURRENT = None
_WORKER = None
_MAX_RESULTS = 256
_CONNECTED = False
_CONNECTION_URL = None
_CONNECTION_REVISION = 0
_JOB_SEQUENCE = 0
_NEXT_CHECK = 0.0


def _discard(job):
    job["cancel"].set()
    _update_result(job,"cancelled")
def _cancel_waiting(auto_only=False):
    keep=deque()
    while _JOBS:
        job=_JOBS.popleft()
        if auto_only and job["manual"]: keep.append(job)
        else: _discard(job)
    _JOBS.extend(keep)
def _cancel_active(auto_only=False):
    if _CURRENT and (not auto_only or not _CURRENT["manual"]) and _RESULTS.get(_CURRENT["id"],{}).get("status")=="generating":
        _discard(_CURRENT)
def _set_connection(url,connected,error=""):
    global _CONNECTED, _CONNECTION_URL, _CONNECTION_REVISION, _NEXT_CHECK
    with _QUEUE_LOCK:
        url=_normalize_url(url)
        _NEXT_CHECK = time.monotonic() + 15
        if connected and _CONNECTED and _CONNECTION_URL==url: return True
        _CONNECTION_REVISION+=1
        _CONNECTED,_CONNECTION_URL=bool(connected),url
        _cancel_active()
        _cancel_waiting()
        return _CONNECTED
def _connection_ok(url):
    with _QUEUE_LOCK: return _CONNECTED and _CONNECTION_URL==_normalize_url(url)


def _check_idle_connection():
    """Probe only while connected and idle. Never hold the queue lock during I/O."""
    global _NEXT_CHECK
    with _QUEUE_LOCK:
        now = time.monotonic()
        if not _CONNECTED or _CURRENT or _JOBS or now < _NEXT_CHECK:
            return
        deadline = _NEXT_CHECK = now + 15
        url = _CONNECTION_URL
    try:
        # A 404 or 405 still means a legacy server answered.
        response = requests.get(f"{url}/", timeout=2)
        if response.status_code not in (502, 503, 504):
            return
    except requests.exceptions.RequestException:
        pass
    with _QUEUE_LOCK:
        if _CONNECTED and _NEXT_CHECK == deadline and not _CURRENT and not _JOBS:
            _set_connection(url, False)


def _audio_dir():
    return Path(getattr(shared, "user_data_dir", "user_data")) / "chatterbox_audio"


def _audio_url(job_id):
    # Keep completed WAVs outside the disposable cache; expose a cache copy
    # through the same allowed Gradio route used by Roleplay Simulator.
    source = _audio_dir() / (job_id + ".wav")
    folder = Path(getattr(shared, "user_data_dir", "user_data")) / "cache" / "chatterbox_audio"
    folder.mkdir(parents=True, exist_ok=True)
    path = (folder / source.name).resolve()
    if not path.is_file():
        try:
            os.link(source, path)
        except FileExistsError:
            pass
        except OSError:
            tmp = folder / (source.name + "." + uuid.uuid4().hex + ".tmp")
            try:
                shutil.copyfile(source, tmp)
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
    route = "gradio_api/file=" if int(gr.__version__.split(".")[0]) >= 5 else "file="
    return "./" + route + quote(path.as_posix(), safe="/:")


def _marker(job_id,speaker="",url=""):
    attrs="".join(f' data-{key}="{html.escape(value,quote=True)}"' for key,value in (("speaker",speaker),("ready-url",url)) if value)
    return f'<div class="chatterbox-job" id="cb-job-{job_id}"{attrs}></div>'


def _update_result(job, status, error="", url=None):
    result = dict(status=status, autoplay=job["autoplay"], sequence=job["sequence"], error=error[:500])
    if url:
        result["url"] = url
    _RESULTS[job["id"]] = result
    _RESULTS.move_to_end(job["id"])
    # WAVs remain on disk; old markers are restored from disk on chat redraw.
    while len(_RESULTS) > _MAX_RESULTS:
        for key, value in _RESULTS.items():
            if value["status"] not in ("queued", "generating"):
                del _RESULTS[key]
                break
        else:
            break


def _enqueue(chunks,params,manual=False,job_id=None):
    global _WORKER, _JOB_SEQUENCE
    with _QUEUE_LOCK:
        if not _CONNECTED or _CONNECTION_URL != _normalize_url(params.get("api_url", "")):
            return None
        if job_id and ((_CURRENT and _CURRENT["id"]==job_id) or any(j["id"]==job_id for j in _JOBS)
                       or (_audio_dir()/(job_id+".wav")).is_file()): return None
        _JOB_SEQUENCE += 1
        job = dict(id=job_id or uuid.uuid4().hex,chunks=chunks,params=dict(params),manual=manual,
                   cancel=threading.Event(), autoplay=True,
                   sequence=_JOB_SEQUENCE, connection_revision=_CONNECTION_REVISION)
        _JOBS.append(job)
        _update_result(job, "queued")
        if _WORKER is None or not _WORKER.is_alive():
            _WORKER = threading.Thread(target=_worker_loop, name="Chatterbox-TTS", daemon=True)
            _WORKER.start()
        _QUEUE_LOCK.notify()
    return job["id"]


def _worker_loop():
    global _CURRENT
    while True:
        with _QUEUE_LOCK:
            while not _JOBS:
                _QUEUE_LOCK.wait()
            job = _JOBS.popleft()
            _CURRENT = job
            _update_result(job, "generating")
        temp = None
        try:
            wav = _render_speech(job["chunks"],job["params"],cancelled=job["cancel"].is_set)
            if wav and not job["cancel"].is_set():
                directory = _audio_dir()
                directory.mkdir(parents=True, exist_ok=True)
                temp = directory / (job["id"] + ".tmp")
                temp.write_bytes(wav)
            with _QUEUE_LOCK:
                if job["cancel"].is_set() or not wav:
                    _update_result(job, "cancelled")
                else:
                    os.replace(temp, _audio_dir() / (job["id"] + ".wav"))
                    try:
                        url = _audio_url(job["id"])
                    except OSError as exc:
                        _update_result(job, "error", str(exc))
                    else:
                        _update_result(job, "ready", url=url)
        except ConnectionUnavailable:
            with _QUEUE_LOCK:
                if job["connection_revision"] == _CONNECTION_REVISION and not job["cancel"].is_set():
                    _set_connection(job["params"]["api_url"], False)
                else:
                    _discard(job)
        except Exception as exc:
            with _QUEUE_LOCK:
                if job["cancel"].is_set():
                    _update_result(job, "cancelled")
                else:
                    _update_result(job, "error", str(exc))
                    print(f"[Chatterbox] Speech skipped: {exc}")
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
            with _QUEUE_LOCK:
                _CURRENT = None


def _cancel_jobs(*,auto_only=False):
    with _QUEUE_LOCK:
        _cancel_active(auto_only)
        _cancel_waiting(auto_only)
def _skip_job(job_id):
    with _QUEUE_LOCK:
        if _CURRENT and _CURRENT["id"]==job_id:
            _cancel_active()
        else:
            for job in _JOBS:
                if job["id"]==job_id:
                    _JOBS.remove(job)
                    _discard(job)
                    break

def _queue_snapshot():
    with _QUEUE_LOCK:
        data={key:dict(value) for key,value in _RESULTS.items()}
        if _CURRENT and _CURRENT["cancel"].is_set() and _CURRENT["id"] in data:
            data[_CURRENT["id"]]["settling"]=True
        connected=_CONNECTED
    payload=html.escape(json.dumps(data,ensure_ascii=False),quote=True)
    speed=_playback_speed(getattr(shared,"chatterbox_params",{}).get("playback_speed",1.25))
    return f'<div id="cb-queue-data" data-jobs="{payload}" data-speed="{speed}" data-connected="{int(connected)}"></div>',connected

def _set_auto_tts(enabled):
    with _SETTINGS_LOCK:
        shared.chatterbox_params=dict(shared.chatterbox_params,enabled=enabled is True)
        _save_settings(shared.chatterbox_params)
    if not enabled:_cancel_jobs(auto_only=True)

def _connection_label(connected):
    return "Connected (Refresh)" if connected else "Disconnected (Refresh)"


def _connection_classes(connected):
    return ["cb-connected" if connected else "cb-disconnected"]


def _connection_update(connected):
    return gr.update(value=_connection_label(connected), elem_classes=_connection_classes(connected))

def history_modifier(history, state=None):
    history = _clean_model_history(history)
    # Keep old embedded players compatible and recover completed jobs after
    # restart/eviction. Do not change the stored history or requeue speech.
    if not isinstance(history, dict) or not isinstance(history.get("visible"), list):
        return history
    visible = history["visible"].copy()
    for i, row in enumerate(visible):
        if not (isinstance(row, (list, tuple)) and len(row) >= 2 and isinstance(row[1], str)):
            continue
        reply = row[1]
        start = reply.find('<div class="chatterbox-player"')
        if start >= 0:
            reply = reply[:start] + reply[start:].replace("<audio controls autoplay ", "<audio controls ", 1)
        def restore(match):
            job_id = match.group(1)
            if (_audio_dir() / (job_id + ".wav")).is_file():
                try:
                    return _marker(job_id,html.unescape(match.group(2) or ""),_audio_url(job_id))
                except OSError:
                    pass
            return match.group(0)
        reply = JOB_MARKER_RE.sub(restore, reply)
        if reply != row[1]:
            visible[i] = [row[0], reply, *row[2:]]
    return dict(history, visible=visible)


def _prepare_chunks(text, params, *, narrator_only=False):
    text = re.sub(r"(?:^|\n)[ \t]*(?:\*\*|__)?[ \t]*Phase(?:[ \t]+\d+)?[ \t]+(?:continues|complete|completed|in progress)(?:[.!…]*)(?:\*\*|__)?[ \t\r\n]*\Z", "", _strip_existing_players(text), flags=re.I)
    return _extract_ordered_chunks(text, params.get("emoji_sfx", True),narrator_only)


def _voice_sections(text, layout):
    """Recover speaker ranges only if they still match this exact message."""
    if not isinstance(layout,dict) or layout.get("version")!=1:
        return None
    body=_strip_existing_players(html.unescape(text))
    if hashlib.sha256(body.encode("utf-8")).hexdigest()!=layout.get("sha256"):
        return None
    sections=layout.get("sections")
    if not isinstance(sections,list) or not sections:
        return None
    cursor=0
    result=[]
    for index, section in enumerate(sections):
        if not isinstance(section,(list,tuple)) or len(section)!=2:
            return None
        actor,length=section
        if (actor is not None and (not isinstance(actor,str) or not actor)) or type(length) is not int or length<=0:
            return None
        end=cursor+length
        if end>len(body):
            return None
        result.append((actor,body[cursor:end]))
        if index<len(sections)-1:
            if body[end:end+2]!="\n\n": return None
            end+=2
        cursor=end
    return result if cursor==len(body) else None


def _prepare_voice_chunks(text,params,speaker="",layout=None):
    """Resolve all reference filenames at enqueue time, in speech order.

    Narration uses the scene owner's narrator. Quoted dialogue and emoji
    effects use the actor that authored that section. Legacy/edited messages
    fall back to their recorded primary speaker, or the owning character.
    Called under the settings lock.
    """
    sections=_voice_sections(text,layout)
    if sections is None:
        sections=[(speaker or "",text)]
    else:
        # The original parser expects the visible (HTML-escaped) chat form.
        sections=[(actor,html.escape(part)) for actor,part in sections]
    chunks=[]
    narrator=params["narrator_ref_audio"]
    for actor,part in sections:
        parsed=_prepare_chunks(part,params,narrator_only=actor is None)
        if parsed is None:
            return None
        speaker_ref=_voices(shared.chatterbox_params,actor)["quotes_ref_audio"] if actor else params["quotes_ref_audio"]
        for role,spoken in parsed:
            ref=speaker_ref if actor is not None and role=="quotes" else narrator
            chunks.append((ref,spoken))
    return chunks


def _chunk_limit(model, language):
    if model == "turbo":
        return 300
    if model == "multilingual":
        return 100 if language in ("ja", "zh") else 200
    return _MAX_CHUNK_CHARS  # Nano and unknown/legacy APIs: 250.


def _split_speech_chunk(text, max_chars=_MAX_CHUNK_CHARS, language="en"):
    text = text.strip()
    cjk = language in ("ja", "zh")
    while len(text) > max_chars:
        if cjk:
            # Japanese and Chinese often have no whitespace between words.
            # Prefer a complete sentence, then a natural clause.
            sentence = max((text.rfind(p, 0, max_chars) + 1 for p in "。！？!?…"), default=0)
            clause = max((text.rfind(p, 0, max_chars) + 1 for p in "、，,；;：:"), default=0)
            if sentence >= max_chars // 2:
                cut = sentence
            elif clause >= max_chars // 2:
                cut = clause
            else:
                cut = text.rfind(" ", 0, max_chars + 1)
                if cut <= 0:
                    cut = sentence or clause or max_chars
        else:
            # Keep the existing English/space-delimited chunking behavior.
            cut = max(text.rfind(p, 0, max_chars + 1) + 1 for p in (". ", "! ", "? ", "… "))
            if cut < max_chars // 2:
                cut = text.rfind(" ", 0, max_chars + 1)
            if cut <= 0:
                cut = max_chars
        # Never split an event token such as [clear throat] into spoken words.
        for tag in _SFX_TAG_RE.finditer(text):
            if tag.start() < cut < tag.end():
                cut = tag.start() or tag.end()
                break
            if tag.start() >= cut:
                break
        yield text[:cut].strip()
        text = text[cut:].lstrip()
    if text:
        yield text


def _render_speech(chunks,params,*,cancelled=lambda:False):
    if not chunks: raise ValueError("No speakable text in the reply.")
    api_url = _normalize_url(params["api_url"])
    if cancelled():
        return b""
    # Detect once per job before splitting so both the language and the
    # chunk policy follow the active server, even after a model switch.
    model, language = _detect_api_model_language(api_url)
    if cancelled():
        return b""
    max_chars = _chunk_limit(model, language)
    parts = []
    for ref, chunk in chunks:
        if model == "multilingual":
            # The Multilingual model does not have Turbo/Nano's native SFX.
            chunk = _SFX_TAG_RE.sub(" ", chunk)
            chunk = re.sub(r"\s+", " ", chunk).strip()
            if not any(c.isalnum() for c in chunk):
                continue
        ref = (ref or "").strip()
        if not ref:
            raise ValueError("Select a reference voice first.")
        for part in _split_speech_chunk(chunk, max_chars, language):
            if parts and parts[-1][1]==ref and len(parts[-1][0])+1+len(part)<=max_chars:
                parts[-1]=(_dedupe_sfx(parts[-1][0]+" "+part),ref)
            else:parts.append((part,ref))
    if not parts or cancelled():
        return b""
    # Turbo and Nano are English-only; their API does not need a language.
    request_language = None if model in ("turbo", "nano") else language
    temperature = _TEMPERATURES.get(model, 1.2)  # Preserve legacy API behavior.
    options = (temperature, _EXAGGERATION, -1, model, language, max_chars)
    key = hashlib.sha256(json.dumps([api_url, parts, options]).encode()).hexdigest()
    wav = _AUDIO_CACHE.get(key)
    if wav is not None:
        _AUDIO_CACHE.move_to_end(key)
    else:
        chunks_wav = []
        for chunk, ref in parts:
            if cancelled():
                return b""
            chunks_wav.append(_synthesize_audio(chunk, api_url, ref, -1, request_language, temperature))
        if cancelled():
            return b""
        wav = _stitch_wav_chunks(chunks_wav)
        if len(wav) <= _MAX_CACHE_BYTES:
            _AUDIO_CACHE[key] = wav
            total = sum(map(len, _AUDIO_CACHE.values()))
            while len(_AUDIO_CACHE) > _MAX_CACHE or total > _MAX_CACHE_BYTES:
                _, oldest = _AUDIO_CACHE.popitem(last=False)
                total -= len(oldest)
    return b"" if cancelled() else wav


def _pretty_turn():
    return next((value for var, value in contextvars.copy_context().items()
                 if var.name == "pretty_context_turn" and isinstance(value, dict)), None)


def _eligible(state, is_chat):
    if not is_chat or getattr(shared,"chatterbox_params",{}).get("enabled") is not True:
        return False
    if state and (state.get("_chatterbox_internal") or state.get("_pretty_context_internal")
                  or state.get("impersonate")
                  or (state.get("stop_event") is not None and state["stop_event"].is_set())):
        return False
    if any(var.name == "scene_helper_internal" and value
           for var, value in contextvars.copy_context().items()):
        return False
    return not getattr(shared, "stop_everything", False)


def _queue_reply(string,state,speaker="",layout=None):
    if not isinstance(string,str) or not _eligible(state,True) or JOB_MARKER_RE.search(html.unescape(string)) or ESCAPED_JOB_RE.search(string):
        return string
    with _SETTINGS_LOCK:
        params = _job_params(_state_character(state))
        if not params.get("enabled") or not _connection_ok(params.get("api_url")): return string
        chunks=_prepare_voice_chunks(string,params,speaker,layout)
        if not chunks: return string
        job_id=_enqueue(chunks,params)
    return string+"\n\n"+_marker(job_id,speaker) if job_id else string


def _finish_pretty_turn(turn, history, state):
    history = _clean_model_history(history)
    rows = history.get("visible") or []
    if not rows or len(rows[-1]) < 2 or not isinstance(rows[-1][1], str):
        return history
    # Use the final, cleaned response only. Attach the ID to VISIBLE history,
    # never internal history or the LLM's reasoning/prompt.
    original_reply = rows[-1][1]
    reply = original_reply
    meta = _message_metadata(history,len(rows)-1)
    if meta.get("roleplay_voice_pending"):return history
    if turn.get("replace_reply_audio"):
        # A user-requested Continue/Regenerate may carry the previous job
        # marker. The new final text needs its own job and cannot reuse it.
        for match in JOB_MARKER_RE.finditer(html.unescape(reply)):
            _skip_job(match.group(1))
        reply = _strip_existing_players(reply)
    speaker = turn.get("roleplay_speaker") or meta.get("roleplay_speaker","")
    modified = _queue_reply(reply,state,speaker,meta.get("roleplay_voice_layout"))
    if modified == original_reply:
        return history
    visible = list(rows)
    row = list(visible[-1])
    row[1] = modified
    visible[-1] = row
    return dict(history, visible=visible)


def output_modifier(string: str, state: dict | None = None, is_chat: bool = False) -> str:
    if not _eligible(state, is_chat):
        return string
    turn = _pretty_turn()
    if turn is not None:
        # Pretty Context invokes this after all continuations, summary and
        # Roleplay Simulator processing. No intermediate reply gets a marker.
        turn["chatterbox_finalize"] = _finish_pretty_turn
        return string
    return _queue_reply(string, state)


def _message_metadata(history,index):
    meta=(history.get("metadata") or {}).get(f"assistant_{index}",{})
    return meta if isinstance(meta,dict) else {}


def _message_job(history,index):
    row=history["visible"][index]
    reply=row[1] if len(row)>1 and isinstance(row[1],str) else ""
    body=_strip_existing_players(reply)
    if not body:return None
    meta=_message_metadata(history,index)
    if meta.get("roleplay_voice_pending"):return None
    prior=JOB_MARKER_RE.search(reply) or JOB_MARKER_RE.search(html.unescape(reply))
    speaker=(html.unescape(prior.group(2) or "") if prior else "") or meta.get("roleplay_speaker","")
    # Content + message identity: stable across redraw/restart, different after edits.
    key=[meta.get("timestamp",index),row[0],body,speaker]
    job_id=prior.group(1) if prior else hashlib.sha256(json.dumps(key,ensure_ascii=False,default=str).encode()).hexdigest()[:32]
    return job_id,speaker,body

def _message_controls(history,owner=""):
    if not isinstance(history,dict) or not isinstance(history.get("visible"),list):return history
    rows=list(history["visible"])
    for index,row in enumerate(rows):
        if not isinstance(row,(list,tuple)) or len(row)<2 or not isinstance(row[1],str) or EXISTING_PLAYER_RE.search(row[1]) or ESCAPED_PLAYER_RE.search(row[1]):continue
        internal=history.get("internal") or []
        if index<len(internal) and len(internal[index])>1 and not internal[index][1]:continue
        message=_message_job(history,index)
        if not message:continue
        job_id,speaker,body=message
        url=""
        if (_audio_dir()/(job_id+".wav")).is_file():
            try:url=_audio_url(job_id)
            except OSError:pass
        rows[index]=[row[0],body+"\n\n"+_marker(job_id,speaker or owner,url),*row[2:]]
    return dict(history,visible=rows)

_prepared_for_ui = False


def _initialize_connection():
    # Oobabooga calls setup before building the extension panels. Register the
    # live bridge here so Roleplay can render its first roster regardless of
    # extension UI order. The UI also initializes if setup was not called.
    params = _load_saved_settings()
    connected, refs, error = _fetch_reference_files(params["api_url"])
    with _SETTINGS_LOCK:
        _set_connection(params["api_url"], connected, error)
        _reference_files[:] = refs
        shared.chatterbox_params = params
        shared.chatterbox_roster_bridge = {"snapshot":_roster_voice_snapshot,"save":_save_roster_voice}
    print(f"[Chatterbox] Roster voice integration v2 loaded: {len(refs)} voices, "
          f"{'connected' if connected else 'disconnected'} ({__file__})")


def setup():
    global _prepared_for_ui
    _initialize_connection()
    _prepared_for_ui = True
    from modules import chat
    original=getattr(chat,"chat_html_wrapper",None)
    if not callable(original) or getattr(original,"_chatterbox_controls",False):return
    @wraps(original)
    def wrapped(history,*args,**kwargs):
        owner=args[4] if len(args)>4 else kwargs.get("character","")
        return original(_message_controls(history,str(owner or "")),*args,**kwargs)
    wrapped._chatterbox_controls=True
    chat.chat_html_wrapper=wrapped

def _message_action(payload, history=None, character=None):
    try:request=json.loads(payload)
    except (ValueError,TypeError):return
    if not isinstance(request,dict):return
    action=request.get("action");job_id=request.get("id")
    if action=="stop":_cancel_jobs();return
    if not isinstance(job_id,str) or not re.fullmatch(r"[0-9a-f]{32}",job_id):return
    if action=="skip":_skip_job(job_id);return
    if action!="play" or not isinstance(history,dict):return
    character = character if character is not None else _state_character(history)
    history=history.get("history",history)
    if not isinstance(history,dict):return
    for index,row in enumerate(history.get("visible") or []):
        if not isinstance(row,(list,tuple)) or len(row)<2:continue
        message=_message_job(history,index)
        if not message or message[0]!=job_id:continue
        with _SETTINGS_LOCK:
            params = _job_params(character)
            if not _connection_ok(params.get("api_url")):return
            chunks=_prepare_voice_chunks(message[2],params,message[1],_message_metadata(history,index).get("roleplay_voice_layout"))
            if chunks:
                _enqueue(chunks,params,manual=True,job_id=job_id)
                return
        with _QUEUE_LOCK:
            _update_result(dict(id=job_id,autoplay=False,sequence=0),"error","No speakable text or unmatched quotation marks.")
        break

def custom_css():
    return r"""
#cb-queue-poll,#cb-queue-state,#cb-action-trigger,#cb-action-payload{display:none!important;}
#cb-refresh-connection,#cb-refresh-connection *{color:#e76565!important;}
#cb-refresh-connection.cb-connected,#cb-refresh-connection.cb-connected *,
#cb-refresh-connection[data-connected="1"]:not(.cb-disconnected),#cb-refresh-connection[data-connected="1"]:not(.cb-disconnected) *{color:#63d286!important;}
.chatterbox-job{margin-top:6px;}
.chatterbox-job audio{display:block;max-width:100%;}
.cb-message-controls{display:flex;align-items:center;gap:6px;}
.cb-message-controls.cb-idle{justify-content:flex-end;}
.cb-action{position:relative;display:inline-block;flex:none;width:25px;height:25px;padding:0;border:1px solid #62666d;border-radius:50%;background:#303237;cursor:pointer;vertical-align:middle;}
.cb-action:hover,.cb-action:focus-visible{background:#484b52;} .cb-action:disabled{opacity:.5;cursor:default;}
.cb-action::before,.cb-action[data-action="skip"]::after{content:"";position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);box-sizing:border-box;}
.cb-action[data-action="play"]::before,.cb-action[data-action="skip"]::before,.cb-action[data-action="skip"]::after{border-style:solid;border-width:5px 0 5px 7px;border-color:transparent transparent transparent #d3d5d8;}
.cb-action[data-action="skip"]::before{left:38%;}.cb-action[data-action="skip"]::after{left:62%;}
.cb-action[data-action="stop"]::before{width:9px;height:9px;background:#d3d5d8;}
#cb-playback-dock{position:fixed;bottom:16px;right:16px;z-index:9999;padding:6px;background:var(--background-fill-primary,#222);border-radius:8px;}
#cb-playback-dock[hidden]{display:none!important;}
"""

def custom_js():
    return r"""
;(() => {
    if (window.__chatterboxQueueMounted) return;
    window.__chatterboxQueueMounted = true;
    const players = new Map(), seen = new Set(), autoplayed = new Set();
    let scheduled = false, mounted = false, baseline = null, latestSequence = -1;
    let dock = null, speed = 1.25;
    function root() { return document.querySelector('gradio-app')?.shadowRoot || document; }
    function parking(r) {
        if (!dock || !dock.isConnected) {
            dock = document.createElement('div');
            dock.id = 'cb-playback-dock';
            (r.body || r).appendChild(dock);
        }
        return dock;
    }
    function place(entry, holder) {
        const audio = entry.audio;
        if (audio.parentNode === holder) return;
        const keepPlaying = entry.wanted || !audio.paused;
        entry.moving = true;
        holder.appendChild(audio);
        if (keepPlaying && !audio.ended && audio.paused) audio.play().catch(() => {});
        requestAnimationFrame(() => { entry.moving = false; });
    }
    function sendAction(action,id) {
        const host=root().querySelector('#cb-action-trigger');
        const button=host?.matches('button')?host:host?.querySelector('button');
        if(!button||button.disabled)return;
        window.__chatterboxAction={action,id};button.click();
    }
    function controls(marker,id,job,connected) {
        const pending=job?.status==='queued'||job?.status==='generating';
        const status=pending?job.status:job?.status||'idle';
        const signature=status+':'+connected+':'+!!job?.settling+':'+(job?.error||'');
        if(marker.dataset.controls===signature&&marker.querySelector('.cb-message-controls'))return;
        marker.dataset.controls=signature;
        marker.hidden=!pending&&!connected&&job?.status!=='error';
        marker.replaceChildren();
        const row=document.createElement('div');row.className='cb-message-controls'+(pending?'':' cb-idle');
        function add(action,label){
            const button=document.createElement('button');button.type='button';button.className='cb-action';button.dataset.action=action;button.title=label;button.setAttribute('aria-label',label);
            if(action==='play'&&job?.settling){button.disabled=true;button.title='Waiting for cancelled request';}
            button.addEventListener('click',event=>{event.preventDefault();event.stopPropagation();sendAction(action,id);});row.append(button);
        }
        if(pending){
            const text=document.createElement('span');text.textContent=status==='queued'?'Audio queued…':'Generating audio…';row.append(text);
            add('skip','Skip generation');add('stop','Stop all generation');
        }else{
            if(job?.status==='error'){const text=document.createElement('span');text.textContent='Audio unavailable';text.title=job.error;row.append(text);}
            if(connected)add('play','Generate audio for this reply');
        }
        marker.append(row);
    }
    function syncConnectionColor(r = root()) {
        const refresh = r.querySelector('#cb-refresh-connection') || document.querySelector('#cb-refresh-connection');
        if (!refresh) return;
        // Gradio can rebuild the button or its label independently of queue
        // markup. Use the actual server-updated label first, not stale DOM data.
        const button = refresh.matches('button') ? refresh : refresh.querySelector('button');
        const label = (button || refresh).textContent.trim().replace(/\s+/g, ' ');
        let connected;
        if (label === 'Connected (Refresh)') connected = true;
        else if (label === 'Disconnected (Refresh)') connected = false;
        else {
            const state = r.querySelector('#cb-queue-data') || document.querySelector('#cb-queue-data');
            if (!state) return;
            connected = state.dataset.connected === '1';
        }
        const value = connected ? '1' : '0';
        if (refresh.dataset.connected !== value) refresh.dataset.connected = value;
        refresh.classList.toggle('cb-connected', connected);
        refresh.classList.toggle('cb-disconnected', !connected);
        // Apply to the actual text-bearing descendants too, so custom Gradio
        // themes and button markup changes cannot override the status color.
        const color = connected ? 'rgb(99, 210, 134)' : 'rgb(231, 101, 101)';
        for (const node of [refresh, ...refresh.querySelectorAll('*')]) {
            if (node.style && (node.style.getPropertyValue('color') !== color || node.style.getPropertyPriority('color') !== 'important')) {
                node.style.setProperty('color', color, 'important');
            }
        }
    }
    function reconcile() {
        scheduled = false;
        const r = root();
        syncConnectionColor(r);
        const data = r.querySelector('#cb-queue-data');
        if (!data) return;
        let jobs;
        try { jobs = JSON.parse(data.dataset.jobs); } catch (_) { return; }
        const connected=data.dataset.connected==='1';
        const rate = Number(data.dataset.speed) || 1.25;
        if (rate !== speed) {
            speed = rate;
            for (const {audio} of players.values()) audio.defaultPlaybackRate = audio.playbackRate = speed;
        }
        if (baseline === null) baseline = new Set(Object.keys(jobs).filter(id => jobs[id].status === 'ready'));
        const markers = [...r.querySelectorAll('[id^="cb-job-"]')];
        const visible = new Set(), candidates = [];
        for (const marker of markers) {
            const id = marker.id.slice(7);
            if (!/^[0-9a-f]{32}$/.test(id)) continue;
            visible.add(id);
            const job = (jobs[id]?.status === 'error' && marker.dataset.readyUrl)
                ? {status:'ready', url:marker.dataset.readyUrl, autoplay:false}
                : jobs[id] || (marker.dataset.readyUrl ? {status:'ready', url:marker.dataset.readyUrl, autoplay:false} : null);
            if (!job || job.status !== 'ready') {
                if(job?.status==='queued'||job?.status==='generating')seen.add(id);
                controls(marker,id,job,connected);
            } else {
                marker.hidden=false;
                let entry = players.get(id);
                if (!entry) {
                    const audio = document.createElement('audio');
                    audio.controls = true; audio.dataset.speaker = marker.dataset.speaker || '';
                    audio.preload = 'metadata';
                    audio.src = job.url;
                    audio.defaultPlaybackRate = audio.playbackRate = speed;
                    entry = {audio, wanted:false, moving:false};
                    audio.addEventListener('play', () => { entry.wanted = true; });
                    audio.addEventListener('pause', () => {
                        if (audio.isConnected && !entry.moving) entry.wanted = false;
                    });
                    audio.addEventListener('ended', () => { entry.wanted = false; schedule(); });
                    players.set(id, entry);
                }
                // Move the SAME audio node on chat redraw; do not recreate or reset it.
                if (entry.audio.parentNode !== marker) {
                    marker.replaceChildren();
                    place(entry, marker);
                }
                if ((seen.has(id) || !baseline.has(id)) && job.autoplay && !autoplayed.has(id))
                    candidates.push({id, job, entry});
            }
        }
        // Keep an active audio node alive in an independent dock while chat HTML
        // is being replaced by the streaming renderer. It remains controllable.
        for (const [id, entry] of players) {
            if (visible.has(id)) continue;
            if ((entry.wanted || !entry.audio.paused) && !entry.audio.ended) place(entry, parking(r));
            else { entry.audio.remove(); players.delete(id); }
        }
        // A newer completed TTS clip replaces older playback, but generating
        // text or queued speech never pauses an existing clip.
        candidates.sort((a,b) => (b.job.sequence || 0) - (a.job.sequence || 0));
        for (const c of candidates) autoplayed.add(c.id);
        const newest = candidates[0];
        if (newest && (newest.job.sequence || 0) > latestSequence) {
            latestSequence = newest.job.sequence || 0;
            newest.entry.audio.play().then(() => {
                if ((newest.job.sequence || 0) !== latestSequence) {
                    newest.entry.wanted = false;
                    newest.entry.audio.pause();
                    return;
                }
                for (const entry of players.values()) {
                    if (entry !== newest.entry) { entry.wanted = false; entry.audio.pause(); }
                }
                schedule();
            }).catch(() => {});

        }
        for (const set of [seen, baseline, autoplayed]) {
            for (const id of set) if (!visible.has(id) && !jobs[id]) set.delete(id);
        }
        if (dock) dock.hidden = !dock.childElementCount;
    }
    function schedule() {
        if (!scheduled) { scheduled = true; requestAnimationFrame(reconcile); }
    }
    function poll() {
        const host = root().querySelector('#cb-queue-poll');
        const button = host?.matches('button') ? host : host?.querySelector('button');
        if (button && !button.disabled) button.click();
        schedule();
    }
    function mount() {
        if (mounted || !root().querySelector('#cb-queue-poll')) return false;
        mounted = true;
        new MutationObserver(schedule).observe(root(), {subtree:true, childList:true, characterData:true, attributes:true, attributeFilter:['data-jobs','data-speed','data-connected']});
        for (const event of ['ended','pause','playing']) root().addEventListener(event, schedule, true);
        poll();
        setInterval(poll, 750);
        return true;
    }
    if (!mount()) {
        const retry = setInterval(() => { if (mounted || mount()) clearInterval(retry); }, 500);
        window.addEventListener('load', mount, {once:true});
    }
})();
"""


def ui():
    global _prepared_for_ui
    if not _prepared_for_ui:
        _initialize_connection()
    _prepared_for_ui = False
    params = shared.chatterbox_params
    connected = _connection_ok(params["api_url"])
    character_menu = shared.gradio.get("character_menu")
    if character_menu is None:
        character_menu = shared.gradio.get("character")
    character_inputs = [character_menu] if character_menu is not None else []
    initial_character = getattr(character_menu, "value", None)
    with _SETTINGS_LOCK:
        initial_voices = _remember_character(initial_character if initial_character is not None else _state_character())

    def choices(value):
        return list(dict.fromkeys([value, *_reference_files]))

    queue_state=gr.HTML(_queue_snapshot()[0],elem_id="cb-queue-state")
    poll_btn=gr.Button("Refresh queue",elem_id="cb-queue-poll")
    action_payload=gr.Textbox(value="",elem_id="cb-action-payload")
    action_btn=gr.Button("Audio action",elem_id="cb-action-trigger")
    history=shared.gradio.get("history")
    if history is None:history=shared.gradio.get("interface_state")
    inputs=[action_payload]+([history] if history is not None else [])
    if history is not None:
        inputs.extend(character_inputs)
    action_btn.click(fn=_message_action,inputs=inputs,outputs=[],queue=False,show_progress="hidden",
        js="(...args) => [JSON.stringify(window.__chatterboxAction||{}), ...args.slice(1)]")
    with gr.Accordion("Chatterbox TTS",open=False):
        with gr.Row():
            enabled=gr.Checkbox(label="Auto Generate",value=params["enabled"])
            emoji_sfx=gr.Checkbox(label="Emoji SFX",value=params["emoji_sfx"])
        with gr.Row():
            api_url=gr.Textbox(label="Chatterbox API URL",value=params["api_url"])
            refresh_btn=gr.Button(_connection_label(connected),elem_id="cb-refresh-connection",elem_classes=_connection_classes(connected))
        with gr.Row():
            voice_controls = [
                gr.Dropdown(label=label, choices=choices(value), value=value, allow_custom_value=True)
                for label, value in zip(("Narrator voice", "Speaker voice"), initial_voices.values())
            ]
        playback_speed=gr.Slider(minimum=0.5,maximum=2.0,step=0.05,label="Playback speed",value=params["playback_speed"])
        previous=[None,None]
        def poll_queue():
            _check_idle_connection()
            markup,online=_queue_snapshot()
            result=[gr.skip() if previous[0]==markup else markup,
                    gr.skip() if previous[1]==online else _connection_update(online)]
            previous[:]=[markup,online]
            return result
        poll_btn.click(fn=poll_queue,inputs=[],outputs=[queue_state,refresh_btn],queue=False,show_progress="hidden",trigger_mode="always_last")

        def sync_settings(emoji, url, speed):
            with _SETTINGS_LOCK:
                old_url = shared.chatterbox_params["api_url"]
                shared.chatterbox_params = dict(shared.chatterbox_params, emoji_sfx=bool(emoji),
                                                 api_url=url, playback_speed=_playback_speed(speed))
                _save_settings(shared.chatterbox_params)
                if _normalize_url(old_url) != _normalize_url(url):
                    _set_connection(url, False)

        def load_voices(character=None):
            with _SETTINGS_LOCK:
                voices = _remember_character(character if character is not None else _state_character())
            return [gr.update(choices=choices(value), value=value) for value in voices.values()]

        def save_narrator(value, character=None):
            _save_voice(character if character is not None else _state_character(), "narrator_ref_audio", value)

        def save_speaker(value, character=None):
            _save_voice(character if character is not None else _state_character(), "quotes_ref_audio", value)

        for control, save in zip(voice_controls, (save_narrator, save_speaker)):
            control.input(fn=save, inputs=[control] + character_inputs, outputs=[],
                          queue=False, show_progress="hidden")
        if character_menu is not None:
            character_menu.change(fn=load_voices, inputs=character_inputs, outputs=voice_controls,
                                  queue=False, show_progress="hidden", trigger_mode="always_last")

        def refresh_connection(url):
            with _SETTINGS_LOCK:
                if _normalize_url(shared.chatterbox_params.get("api_url"))!=_normalize_url(url):
                    shared.chatterbox_params=dict(shared.chatterbox_params,api_url=url)
                    _save_settings(shared.chatterbox_params)
                    _set_connection(url,False)
            online,files,error=_fetch_reference_files(url)
            with _SETTINGS_LOCK:
                if _normalize_url(shared.chatterbox_params["api_url"]) != _normalize_url(url):
                    return gr.skip()
                _set_connection(url,online,error)
                if online:
                    _reference_files[:] = files
                previous[1] = online
                return _connection_update(online)

        refresh_btn.click(fn=refresh_connection, inputs=[api_url], outputs=[refresh_btn],
                          queue=False, show_progress="hidden").then(
            fn=load_voices, inputs=character_inputs, outputs=voice_controls, queue=False, show_progress="hidden"
        )
        enabled.input(fn=_set_auto_tts,inputs=[enabled],outputs=[],queue=False,trigger_mode="always_last")
        all_inputs = [emoji_sfx, api_url, playback_speed]
        for comp in all_inputs:comp.change(fn=sync_settings,inputs=all_inputs,outputs=[],queue=False)
