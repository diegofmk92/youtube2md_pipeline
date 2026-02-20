# DECISIONS.md (Codex Anchor) — YouTube→MD Pipeline

1) Lenguaje: Python ≥ 3.10, ejecución local en macOS, todo por terminal.
2) Entorno: venv obligatorio; dependencias siempre desde `requirements.txt`.
3) API: YouTube Data API v3 es fuente oficial para listado + metadatos (title/description/tags).
4) Audio: `yt-dlp` solo se usa si hace falta ASR (nunca por defecto).
5) Transcripción: prioridad YouTube captions; fallback a `whisper.cpp` si no hay transcript y `--no-asr` NO está activo.
6) Orden de proceso: cronológico ascendente (antiguo → nuevo) por `publishedAt` (determinista).
7) Fuente de verdad del estado: `manifest.jsonl` (único estado autoritativo; los `.md` no “mandan”).
8) “Ya procesado” = existe al menos 1 línea en manifest con `status:"ok"` para ese `video_id`.
9) Manifest: JSONL estricto, 1 vídeo = 1 línea, schema cerrado (video_id/status/transcript_source/generated_files/error_reason/run_id/timestamp).
10) Política append-only: el manifest nunca se sobrescribe ni se compacta durante la ejecución.
11) Incremental cerrado: procesar = detectados − (con status ok); errores se reintentan automáticamente en runs posteriores.
12) `--force`: reprocesa todo y añade nuevas líneas al manifest (sin sobrescrituras).
13) Dataset de salida fijo (en `--out`): `videos/`, `manifest.jsonl`, `All-in-one.md`, `summary.md` (no crear extras).
14) Markdown por vídeo fijo: `videos/<video_id>.md` con Título/Descripción/Transcripción (sin front-matter).
15) Prohibiciones dentro del Markdown: NO URLs, NO IDs, NO timestamps (RAG-first limpio).
16) `All-in-one.md`: se regenera siempre; concatena todos los `.md` en orden cronológico con separador `---`.
17) `summary.md`: libre, pero debe incluir totales, conteos por tipo de transcript, lista de errores por `video_id`, duración del run.
18) Exit codes: 0 si el run completo termina aunque haya errores por vídeo; !=0 solo para fallo global (setup/API/permisos/deps).
19) No refactor / no rediseño: prohibido cambiar arquitectura/contrato/estructura o “mejorar” sin orden explícita.
20) Si hay duda: asumir “mínimo cambio + determinismo”; preferir NO tocar artefactos existentes y registrar en manifest/summary; si bloquea, parar y pedir input mínimo.

- [2026-02-18T13:35:45Z] HOTFIX: Se detectó incumplimiento del contrato "1 vídeo = 1 línea" en manifest.jsonl (duplicado de video_id aa5b3db3982).
  Acción: backup + deduplicación (se conserva la entrada más reciente por timestamp) para restaurar el invariante contractual.
  Nota: reparación única para corregir estado temprano; a partir de aquí manifest vuelve a operar como fuente de verdad.

- [2026-02-18] Convención de ejecución y pruebas:
  - El directorio `out/` se considera **salida local de referencia** del proyecto.
  - Las ejecuciones de prueba (smoke tests, validaciones de fase, re-runs controlados) deben usar siempre directorios temporales con el patrón `/tmp/y2md_*`.
  Motivo: evitar contaminación del estado de referencia, facilitar validación limpia por fase y preservar trazabilidad del pipeline.

- Se permite `manifest.jsonl` incluir líneas globales sin `video_id` para errores de ejecución temprana: `{"type":"run_error",...}`.
- Estas líneas NO cuentan como “1 vídeo = 1 línea”; el invariante aplica solo a entradas con `video_id`.
- En fallos sin red/DNS, el run debe crear siempre `summary.md` y añadir 1 línea `type="run_error"` en `manifest.jsonl`.
