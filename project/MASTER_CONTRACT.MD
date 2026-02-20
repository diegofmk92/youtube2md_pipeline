# MASTER_CONTRACT — PIPELINE “YOUTUBE → MD” (Codex Laws)

## 0) Propósito (qué estamos construyendo)
Pipeline local que, dado un **ID/URL de canal**, genera en una carpeta `--out`:

- `videos/<video_id>.md` (título + descripción + transcripción, limpio)
- `All-in-one.md` (compilado de todos los .md)
- `summary.md` (resumen del run + errores)
- `manifest.jsonl` (registro técnico por vídeo; NO se vectoriza)

Diseño **RAG-first**: Markdown listo para vectorizar sin limpieza posterior.

---

## 1) Outputs (contrato de salida)
Estructura **cerrada** en `--out`:

out/
- videos/
- manifest.jsonl
- All-in-one.md
- summary.md

**Prohibido** crear archivos/carpetas adicionales fuera de lo anterior.

---

## 2) Decisiones cerradas (no reabrir)
### Stack cerrado
- Lenguaje: **Python ≥ 3.10**
- YouTube metadata/listado: **YouTube Data API v3**
- Descarga audio (solo si hace falta ASR): **yt-dlp**
- ASR local (fallback): **whisper.cpp** (si permitido por flags)

### Políticas cerradas (comportamiento)
- **Orden determinista:** procesar vídeos **antiguo → nuevo** por `publishedAt`.
- **Fuente de verdad del estado:** **solo** `manifest.jsonl`.
- “Ya procesado” = existe **al menos una línea** en `manifest.jsonl` con:
  - `video_id == X` y `status == "ok"`
- **Incremental (default):**
  - procesa: `detectados − ok_en_manifest`
  - errores se reintentan en runs futuros
- **NO refrescar antiguos:** no recalcular ni actualizar metadatos/transcripciones de vídeos ya `ok` (salvo `--force`).
- Ejecuciones de prueba y validación deben usar directorios temporales `/tmp/y2md_*`.
- El directorio `out/` queda reservado exclusivamente como salida local de referencia.

### Manifest (invariantes)
- `manifest.jsonl` es **append-only** (histórico). Nunca se reescribe.
- Errores por vídeo: se registran y el run continúa.
- Errores globales: abortan con exit code ≠ 0.
- 1 vídeo = 1 línea (para entradas con `video_id`).
- Incremental se basa exclusivamente en `status:"ok"` en manifest.
- Se permiten líneas globales sin `video_id` para errores tempranos de ejecución (`type:"run_error"`). Estas no computan en el invariante.



---

## 3) Reglas “NO HACER” (hard rules)
- No rediseñar arquitectura, no cambiar este contrato.
- No añadir mejoras/feature creep “ya que estamos”.
- No introducir outputs extra (DB externa, colas, servicios cloud, etc.).
- No meter **URLs/IDs/timestamps/front-matter** dentro del cuerpo de los Markdown.
- No usar la existencia de `.md` como señal de “procesado” (solo vale manifest).
- No acciones destructivas (borrados/cambios irreversibles) sin pausa + explicación + confirmación.


---

## 4) Manifest (schema mínimo cerrado)
`manifest.jsonl`: **JSONL estricto**, 1 vídeo = 1 línea, campos obligatorios:

{
  "video_id": "string",
  "status": "ok | error",
  "transcript_source": "youtube | asr | none",
  "generated_files": ["path"],
  "error_reason": "string | null",
  "run_id": "string",
  "timestamp": "ISO-8601"
}

---

## 5) Formato Markdown individual (cerrado)
`videos/<video_id>.md`:

# <Título>

## Descripción
<descripción>

## Transcripción
<texto o vacío>

Prohibido: IDs, URLs, timestamps, front-matter.

---

## 6) Fases (solo lo esencial) + criterios de completado (gates)

### FASE 0 — Setup + smoke test
**Debe existir y funcionar:**
- venv Python ≥ 3.10
- deps desde `requirements.txt`
- `yt-dlp` en PATH
- credenciales API accesibles
- (si ASR) whisper.cpp operativo + modelo
**GATE:** run con 1 vídeo/canal mínimo completa sin crash global y crea:
`videos/`, `manifest.jsonl`, `All-in-one.md`, `summary.md`.

### FASE 1 — Base incremental + estructura cerrada
- Crear estructura fija de salida.
- Implementar manifest schema + append-only.
- Incremental: segundo run inmediato produce `nuevos = 0`.
**GATE:** re-run seguro y `nuevos = 0` tras primera ejecución completa.

### FASE 2 — Ingesta (IDs + metadatos)
- Listar todos los `video_id` del canal en orden antiguo→nuevo.
- Para vídeos nuevos: `title`, `description`, `tags[]` (vacío si no hay).
**GATE:** cada vídeo nuevo tiene metadatos o línea `status="error"` en manifest.

### FASE 3 — Transcripción (YouTube → ASR)
- Prioridad: transcript YouTube (texto plano, sin timestamps).
- Fallback ASR solo si no hay transcript y `--no-asr` no activo.
- Si `--no-asr`: no descargar audio; `transcript_source="none"`.
**GATE:** cada vídeo nuevo define `transcript_source`.

### FASE 4 — Generación MD + compilados
- Generar `videos/<video_id>.md` con formato cerrado.
- Regenerar `All-in-one.md` siempre, concatenando todos los `.md` por orden antiguo→nuevo con separador `---`.
- Generar `summary.md` con totales + errores por `video_id` + duración.
**GATE:** los 4 artefactos existen y cuadran con manifest.

### FASE 5 — CLI (final)
Comando único:
`script --channel <URL|ID> --out "<carpeta>"`

Flags:
- `--no-asr`
- `--force` (reprocesa todos; añade nuevas líneas al manifest)

Exit codes:
- `0` = run completo (aunque haya errores por vídeo)
- `!=0` = fallo global (setup/permisos/API/deps)

**GATE FINAL:** re-ejecución segura, incremental, determinista y auditable.

---

## 7) Definición de “DONE”
El proyecto está “DONE” cuando pasa el **GATE FINAL** de Fase 5.
