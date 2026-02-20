# SNAPSHOT_05 — CLI Final + Determinismo

FASE ACTIVA: 5

OBJETIVO:
CLI única estable + flags cerrados + comportamiento determinista.

CLI:
script --channel <URL|ID> --out "<carpeta>"

FLAGS:
--no-asr
--force

EXIT CODES:
0 → run completo
!=0 → fallo global

TAREAS:
1. Implementar CLI
2. Probar:
   - run default
   - run default inmediato → nuevos=0
   - run --no-asr
   - run --force
3. Confirmar manifest append-only
4. Confirmar no outputs fuera de contrato

GATE FINAL PASS:
- determinismo confirmado
- incremental confirmado
- manifest intacto
- estructura cerrada respetada

GATE FAIL:
- cualquier desviación del contrato
