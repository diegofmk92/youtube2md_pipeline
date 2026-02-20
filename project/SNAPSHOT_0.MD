# SNAPSHOT_00 — Setup + Smoke Test

FASE ACTIVA: 0

OBJETIVO:
Entorno listo + run mínimo exitoso creando los 4 artefactos contractuales.

TAREAS:
1. Crear/activar venv + instalar requirements
2. Verificar yt-dlp en PATH
3. Verificar credenciales YouTube API
4. Ejecutar pipeline con canal pequeño o 1 vídeo
5. Confirmar creación de:
   - out/videos/
   - out/manifest.jsonl
   - out/All-in-one.md
   - out/summary.md

GATE PASS:
- exit code 0
- existen los 4 artefactos
- manifest tiene ≥1 línea válida

GATE FAIL:
- falta artefacto
- crash global
