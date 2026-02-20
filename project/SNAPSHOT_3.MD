# SNAPSHOT_03 — Transcripción

FASE ACTIVA: 3

OBJETIVO:
Transcript limpio (sin timestamps) por vídeo nuevo.

PRIORIDAD:
1. YouTube transcript
2. Fallback ASR (si no --no-asr)

TAREAS:
1. Intentar transcript YouTube
2. Si falla:
   - si --no-asr → transcript vacío
   - si no → yt-dlp + whisper.cpp
3. Registrar transcript_source en manifest

GATE PASS:
- cada vídeo nuevo tiene transcript_source definido
- texto sin timestamps
- respeta --no-asr

GATE FAIL:
- incluye timestamps
- ejecuta ASR con --no-asr
