<div align="right">
  <a href="https://ko-fi.com/supermegaman">
    <img src="https://img.shields.io/badge/Ko--fi-F16061?style=flat&logo=ko-fi&logoColor=white" alt="Ko-fi" height="24" />
  </a>
</div>

# Chatterbox TTS for Oobabooga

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

## What's included

Each release includes royalty-free voices and installers for **Windows and Linux**. The installer sets up Chatterbox and creates the local API server that connects it to Oobabooga.

Start the server with `run.bat` on Windows or `./run.sh` on Linux. Choose **Nano**, **Turbo**, or **Multilingual** and select CPU or NVIDIA GPU. The extension connects to `http://127.0.0.1:7000` by default.

## How speech generation works

- **Language** — The extension checks the active model before each reply. For Multilingual, it uses the language you selected at startup. Otherwise, it defaults to English. The reply must already be in the selected language.
- **Random seed** — The extension always sends `-1`, so the server leaves the seed unset. The same line can sound different each time it's generated.
- **Temperature, Top P and Top K** — The bundled server uses each model's default settings. The extension sends a temperature of `1.2`, but the server ignores it.

## Automatic chunking

The extension splits long replies into smaller sections, then joins the audio for playback. It prefers natural breaks, including Japanese and Chinese punctuation.

| Active model | Maximum characters per section |
| --- | ---: |
| Nano | 250 |
| Turbo | 300 |
| Multilingual · Japanese or Chinese | 100 |
| Multilingual · Other languages | 200 |
| Unknown model | 250 |
