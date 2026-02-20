# SNAPSHOT_01 — Base Incremental

FASE ACTIVA: 1

OBJETIVO:
Estructura cerrada + manifest append-only + incremental estable.

TAREAS:
1. Crear estructura out/ fija
2. Implementar manifest.jsonl (schema cerrado)
3. Detectar vídeos nuevos SOLO vía manifest
4. Ejecutar run 1
5. Ejecutar run 2 inmediato (mismos inputs)

GATE PASS:
- run 1 genera artefactos
- run 2 reporta nuevos=0
- manifest no se reescribe

GATE FAIL:
- reprocesa ok
- usa .md como señal
- reescribe manifest
