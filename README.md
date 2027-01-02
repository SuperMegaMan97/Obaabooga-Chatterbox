<div align="right">
  <a href="https://ko-fi.com/supermegaman">
    <img src="https://img.shields.io/badge/Ko--fi-F16061?style=flat&logo=ko-fi&logoColor=white" alt="Ko-fi" height="24" />
  </a>
</div>

# Chatterbox TTS for Oobabooga v1.2

Read chat replies aloud with separate voices for narration and dialogue.

<div align="center">
  <a href="https://youtu.be/bvw3M4USr84">
    <img src="https://img.youtube.com/vi/bvw3M4USr84/maxresdefault.jpg" alt="Chatterbox Extension Demo" width="800">
  </a>
  <br>
  <a href="https://youtu.be/bvw3M4USr84">
    <strong>▶ Watch Demo on YouTube</strong>
  </a>
</div>

## Install

From your Oobabooga folder, run

```sh
git clone https://github.com/SuperMegaMan97/Obaabooga-Chatterbox.git user_data/extensions/Obaabooga-Chatterbox
```

Restart Oobabooga and enable the extension in the Session tab. Start your Chatterbox API and check the connection in the Chatterbox TTS panel.

## Voices

Choose a character in Oobabooga, then select the Narrator voice for narration and the Speaker voice for quoted dialogue. Each selected character gets an entry in `settings.json`. Changing either voice saves that choice immediately. Switching back restores both voices. Keep your existing `settings.json` when updating. New characters use the global defaults (`Narrator.wav` and `Speaker.wav`).

With the updated Roleplay Simulator installed, party members and MOBs also have a speaker voice selector in their roster cards. Both extensions use the same character profiles and settings writer. The simulator records which character authored each portion of its finalized message, so Chatterbox uses the correct dialogue reference while retaining the scene character's narrator. The combat preparation preview is not synthesized. Manual playback uses the same recorded attribution for new messages; older, edited or summarized messages without a matching layout use the primary speaker/default voices. Previously generated WAVs are retained.

## Features

- Turn on Auto Generate to read new replies aloud.
- Play, skip, or stop audio from chat.
- Enable Emoji SFX for sounds like chuckles 😁 and laughter 😄 on supported models. Adjacent emojis with the same sound play once.
- When disconnected, the extension leaves chat alone.

## Automatic model settings

The extension checks the API before each job. Top P and Top K use the server defaults. Turbo and Nano use English automatically, while Multilingual uses the server-selected language. The temperatures below are sent to the API, but Unified API V3 currently uses the model's sampling defaults.

| Model | Temperature | Chunk limit (characters) | Language |
| --- | ---: | ---: | --- |
| Multilingual | 0.8 | 200 (100 for Japanese or Chinese) | API language |
| Turbo | 0.95 | 300 | English |
| Nano | 1.25 | 250 | English |
| Unknown or legacy | 1.2 | 250 | English |

## Update v1.2

Added Roleplay Simulator integration, allowing party members, MOBs, and summoned creatures to select and synchronize their voices directly with Chatterbox. Multi-character replies now use each character’s own dialogue voice, with separate narration and playback of finalized combat outcomes instead of preparation previews.
