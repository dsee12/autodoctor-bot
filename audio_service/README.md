---
title: AutoDoctor Audio Service
emoji: 🔊
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
---

# AutoDoctor Audio Service

Experimental engine-knock audio classifier for the AutoDoctor Telegram bot.

## Hugging Face Spaces setup

Create a new **Docker Space**, then deploy this folder's contents (or connect the repository and set the Space root directory to `audio_service`).

In Space Settings → Variables and secrets, add:
- Secret: `AUDIO_SERVICE_TOKEN` — a long random value known only to the Space and the Telegram bot.

Optional variable:
- `AUDIO_MODEL_ID` — defaults to `cxlrd/revix-AST-engine-knock`.

The model loads on CPU at startup. The first startup can take several minutes. Free CPU hardware may be slow or may run out of memory; if that happens, select a larger Space hardware tier.

## API

- `GET /health` — service status.
- `POST /analyze` — multipart field `file`, with header `Authorization: Bearer <AUDIO_SERVICE_TOKEN>`.

Accepted formats: WAV, MP3, OGG, OGA, M4A, AAC, FLAC, WEBM. Maximum upload: 20 MB.

The model is a binary engine-knock classifier, not a general classifier for brakes, suspension, transmission, or exhaust. Its labels/scores are experimental signals and must not be presented as a confirmed fault or calibrated probability. Inspect the returned labels before mapping them to user-facing wording.
