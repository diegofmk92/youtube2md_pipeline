# SNAPSHOT_02 — Ingesta IDs + Metadatos

FASE ACTIVA: 2

OBJETIVO:
Listado completo y ordenado antiguo→nuevo + metadatos de vídeos nuevos.

TAREAS:
1. Resolver canal → listado completo de video_id
2. Ordenar determinísticamente antiguo→nuevo
3. Para vídeos NUEVOS:
   - title
   - description
   - tags[]
4. Registrar línea en manifest por vídeo

GATE PASS:
- orden determinista
- cada vídeo nuevo tiene línea manifest

GATE FAIL:
- orden no estable
- falta registro manifest
