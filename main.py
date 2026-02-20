#!/usr/bin/env python3
"""FASE 4: generación Markdown + compilados (sin adelantar fases posteriores)."""

from __future__ import annotations

import argparse
import html
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen
from uuid import uuid4
import xml.etree.ElementTree as ET

YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
YOUTUBE_TIMEDTEXT_BASE = "https://www.youtube.com/api/timedtext"
TRANSIENT_HTTP_CODES = {429, 500, 502, 503, 504}
TIMESTAMP_CUE_RE = re.compile(
    r"^\s*(\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?\s*-->\s*(\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?\s*$"
)
TIMESTAMP_LINE_RE = re.compile(r"^\s*\[?(\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?\]?\s*$")
CHAPTER_LINE_RE = re.compile(r"^\s*(\d{1,2}:)?\d{1,2}:\d{2}\s+\S+")
URL_RE = re.compile(r"https?://\S+|www\.\S+")
HTTP_5XX_RE = re.compile(r"\b(500|502|503|504)\b")


class StageError(RuntimeError):
    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage
        self.message = message


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YouTube -> MD (FASE 5)")
    parser.add_argument("--channel", required=True, help="URL o ID de canal")
    parser.add_argument("--out", required=True, help="Carpeta de salida")
    parser.add_argument(
        "--no-asr",
        action="store_true",
        help="No ejecutar fallback ASR cuando no exista transcript de YouTube",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reprocesa todos los videos y agrega nuevas lineas al manifest",
    )
    parser.add_argument(
        "--cookies-from-browser",
        default="",
        help="Browser para extraer cookies de yt-dlp (chrome|firefox|safari|edge)",
    )
    parser.add_argument(
        "--cookies",
        default="",
        help="Ruta a cookies.txt (formato Netscape) para yt-dlp",
    )
    return parser.parse_args()


def now_ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_api_key() -> str:
    api_key = os.getenv("YOUTUBE_API_KEY", "").strip()
    if not api_key:
        raise StageError("env", "Falta YOUTUBE_API_KEY en el entorno.")
    return api_key


def ensure_out_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def write_summary(
    out_dir: Path,
    status: str,
    stage: str,
    message: str,
    extra: dict[str, int] | None = None,
) -> None:
    summary_path = out_dir / "summary.md"
    lines = [
        "# Summary",
        "",
        f"RESULTADO: {status}",
        f"stage: {stage}",
        f"error_reason: {message}",
    ]
    if extra:
        lines.extend(
            [
                f"total_videos: {extra.get('total_videos', 0)}",
                f"nuevos: {extra.get('nuevos', 0)}",
                f"ya_ok: {extra.get('ya_ok', 0)}",
                f"ok: {extra.get('ok', 0)}",
                f"error: {extra.get('error', 0)}",
            ]
        )
    lines.append("duration_seconds: 0")
    summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_phase4_summary(
    out_dir: Path,
    *,
    totals: dict[str, int],
    transcript_counts: dict[str, int],
    transcript_issue_counts: dict[str, int],
    video_errors: list[tuple[str, str]],
    duration_seconds: int,
) -> None:
    summary_path = out_dir / "summary.md"
    lines = [
        "# Summary",
        "",
        "RESULTADO: PASS",
        "stage: complete",
        "error_reason: run completed",
        f"total_videos: {totals.get('total_videos', 0)}",
        f"nuevos: {totals.get('nuevos', 0)}",
        f"ya_ok: {totals.get('ya_ok', 0)}",
        f"ok: {totals.get('ok', 0)}",
        f"error: {totals.get('error', 0)}",
        f"transcript_youtube: {transcript_counts.get('youtube', 0)}",
        f"transcript_asr: {transcript_counts.get('asr', 0)}",
        f"transcript_none: {transcript_counts.get('none', 0)}",
        f"transcript_errors: {transcript_issue_counts.get('errors', 0)}",
        f"transcript_rate_limited_429: {transcript_issue_counts.get('rate_limited_429', 0)}",
        f"duration_seconds: {duration_seconds}",
        "errores:",
    ]
    if video_errors:
        for video_id, reason in video_errors:
            lines.append(f"- {video_id}: {reason}")
    else:
        lines.append("- ninguno")
    summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def append_run_error(out_dir: Path, stage: str, message: str) -> None:
    manifest_path = out_dir / "manifest.jsonl"
    payload = {
        "type": "run_error",
        "status": "error",
        "stage": stage,
        "error_reason": message,
        "ts": now_ts(),
    }
    with manifest_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=True) + "\n")


def yt_get(endpoint: str, params: dict[str, str], *, stage: str) -> dict:
    api_key = get_api_key()
    req_params = dict(params)
    req_params["key"] = api_key
    url = f"{YOUTUBE_API_BASE}/{endpoint}?{urlencode(req_params)}"

    backoff_seconds = [1, 2, 4]
    last_error: Exception | None = None

    for attempt in range(1, 4):
        try:
            request = Request(url, headers={"Accept": "application/json"})
            with urlopen(request, timeout=30) as response:
                payload = response.read().decode("utf-8")
            data = json.loads(payload)
            if isinstance(data, dict) and isinstance(data.get("error"), dict):
                err = data["error"]
                code = err.get("code", "unknown")
                message = err.get("message", "unknown error")
                raise StageError(stage, f"YouTube API error {code}: {message}")
            return data
        except HTTPError as exc:
            last_error = exc
            if exc.code in TRANSIENT_HTTP_CODES and attempt < 3:
                time.sleep(backoff_seconds[attempt - 1])
                continue
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                body = ""
            if body:
                try:
                    payload = json.loads(body)
                    err = payload.get("error", {}) if isinstance(payload, dict) else {}
                    code = err.get("code", exc.code)
                    message = err.get("message", exc.reason)
                    raise StageError(stage, f"YouTube API error {code}: {message}")
                except (json.JSONDecodeError, AttributeError):
                    raise StageError(stage, f"HTTP {exc.code}: {body[:200]}")
            raise StageError(stage, f"HTTP {exc.code}: {exc.reason}")
        except URLError as exc:
            last_error = exc
            if attempt < 3:
                time.sleep(backoff_seconds[attempt - 1])
                continue
            raise StageError(stage, f"Network error: {exc.reason}")
        except json.JSONDecodeError as exc:
            last_error = exc
            raise StageError(stage, f"JSON inválido de YouTube API: {exc}")
        except StageError:
            raise

    raise StageError(stage, f"Fallo de red/API tras reintentos: {last_error}")


def http_get_text(url: str, *, stage: str, timeout: int = 30) -> str:
    backoff_seconds = [1, 2, 4]
    last_error: Exception | None = None

    for attempt in range(1, 4):
        try:
            request = Request(url, headers={"Accept": "*/*"})
            with urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            last_error = exc
            if exc.code in TRANSIENT_HTTP_CODES and attempt < 3:
                time.sleep(backoff_seconds[attempt - 1])
                continue
            raise StageError(stage, f"HTTP {exc.code}: {exc.reason}")
        except URLError as exc:
            last_error = exc
            if attempt < 3:
                time.sleep(backoff_seconds[attempt - 1])
                continue
            raise StageError(stage, f"Network error: {exc.reason}")

    raise StageError(stage, f"Fallo de red tras reintentos: {last_error}")


def parse_channel_input(channel_value: str) -> tuple[str, str]:
    value = channel_value.strip()
    if not value:
        raise StageError("channel_resolution", "--channel vacío.")

    if value.startswith("@"):
        return ("handle", value[1:])
    if value.startswith("UC") and len(value) >= 20:
        return ("channel_id", value)

    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise StageError(
            "channel_resolution",
            "Formato de --channel no soportado. Usa @handle o URL /channel/<ID>."
        )

    host = parsed.netloc.lower()
    if "youtube.com" not in host and "youtu.be" not in host:
        raise StageError(
            "channel_resolution",
            "Dominio no soportado. Usa URL de YouTube con @handle o /channel/<ID>."
        )

    path_parts = [part for part in parsed.path.split("/") if part]
    if not path_parts:
        raise StageError(
            "channel_resolution", "URL de canal inválida. Usa @handle o /channel/<ID>."
        )

    first = path_parts[0]
    if first.startswith("@"):
        return ("handle", first[1:])
    if first == "channel" and len(path_parts) > 1:
        return ("channel_id", path_parts[1])
    if first == "c":
        raise StageError(
            "channel_resolution",
            "Formato /c/<name> no soportado. Usa @handle o /channel/<ID>."
        )

    # Caso ambiguo conservador (incluye /user/* y rutas no explícitas)
    raise StageError(
        "channel_resolution",
        "Formato de canal ambiguo/no soportado. Usa @handle o /channel/<ID>."
    )


def resolve_uploads_playlist_id(channel_value: str) -> str:
    channel_kind, channel_identifier = parse_channel_input(channel_value)
    params = {"part": "contentDetails", "maxResults": "1"}
    if channel_kind == "handle":
        params["forHandle"] = channel_identifier
    else:
        params["id"] = channel_identifier

    data = yt_get("channels", params, stage="channels")
    items = data.get("items", [])
    if not items:
        raise StageError(
            "channels", "No se encontró el canal con el identificador proporcionado."
        )

    content_details = items[0].get("contentDetails", {})
    related_playlists = content_details.get("relatedPlaylists", {})
    uploads_id = related_playlists.get("uploads")
    if not uploads_id:
        raise StageError("channels", "El canal no expone playlist de uploads.")
    return uploads_id


def list_all_video_ids(uploads_playlist_id: str) -> list[str]:
    ordered_unique_ids: list[str] = []
    seen: set[str] = set()
    page_token = ""

    while True:
        params = {
            "part": "contentDetails",
            "playlistId": uploads_playlist_id,
            "maxResults": "50",
        }
        if page_token:
            params["pageToken"] = page_token

        data = yt_get("playlistItems", params, stage="playlistItems")
        for item in data.get("items", []):
            vid = item.get("contentDetails", {}).get("videoId")
            if vid and vid not in seen:
                seen.add(vid)
                ordered_unique_ids.append(vid)

        page_token = data.get("nextPageToken", "")
        if not page_token:
            break

    return ordered_unique_ids


def batched(values: list[str], size: int) -> list[list[str]]:
    return [values[i : i + size] for i in range(0, len(values), size)]


def parse_published_at_sort_key(value: str, video_id: str) -> tuple[int, datetime, str]:
    if not value:
        return (1, datetime.max.replace(tzinfo=timezone.utc), video_id)
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (0, dt, video_id)
    except ValueError:
        return (1, datetime.max.replace(tzinfo=timezone.utc), video_id)


def clean_transcript_text(text: str) -> str:
    clean_lines: list[str] = []
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        if line.isdigit():
            continue
        if TIMESTAMP_CUE_RE.match(line):
            continue
        if TIMESTAMP_LINE_RE.match(line):
            continue
        clean_lines.append(line)
    return "\n".join(clean_lines).strip()


def clean_markdown_body_text(text: str | None) -> str:
    if not text:
        return ""

    clean_lines: list[str] = []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    for raw_line in normalized.split("\n"):
        line = URL_RE.sub("", raw_line).strip()
        if not line:
            continue
        if TIMESTAMP_CUE_RE.match(line):
            continue
        if TIMESTAMP_LINE_RE.match(line):
            continue
        if CHAPTER_LINE_RE.match(line):
            continue
        clean_lines.append(re.sub(r"\s+", " ", line))

    return "\n".join(clean_lines).strip()


def render_video_markdown(title: str | None, description: str | None, transcript: str | None) -> str:
    safe_title = clean_markdown_body_text(title) or "Sin título"
    safe_description = clean_markdown_body_text(description)
    safe_transcript = clean_markdown_body_text(transcript)
    return (
        f"# {safe_title}\n\n"
        "## Descripción\n"
        f"{safe_description}\n\n"
        "## Transcripción\n"
        f"{safe_transcript}\n"
    )


def write_video_markdown(
    videos_dir: Path,
    *,
    video_id: str,
    title: str | None,
    description: str | None,
    transcript: str | None,
) -> str:
    videos_dir.mkdir(parents=True, exist_ok=True)
    rel_path = f"videos/{video_id}.md"
    file_path = videos_dir / f"{video_id}.md"
    file_path.write_text(
        render_video_markdown(title, description, transcript),
        encoding="utf-8",
    )
    return rel_path


def regenerate_all_in_one(out_dir: Path, ordered_video_ids: list[str]) -> None:
    videos_dir = out_dir / "videos"
    all_in_one_path = out_dir / "All-in-one.md"

    sections: list[str] = []
    for video_id in ordered_video_ids:
        md_path = videos_dir / f"{video_id}.md"
        if not md_path.exists():
            continue
        content = md_path.read_text(encoding="utf-8").strip()
        if content:
            sections.append(content)

    compiled = "\n\n---\n\n".join(sections).strip()
    if compiled:
        compiled += "\n"
    all_in_one_path.write_text(compiled, encoding="utf-8")


def select_caption_track(xml_payload: str) -> dict[str, str] | None:
    if not xml_payload.strip():
        return None
    try:
        root = ET.fromstring(xml_payload)
    except ET.ParseError:
        return None

    tracks: list[dict[str, str]] = []
    for track in root.findall("track"):
        attrs = {k: str(v) for k, v in track.attrib.items()}
        if attrs.get("lang_code"):
            tracks.append(attrs)

    if not tracks:
        return None

    preferred_langs = ("es", "es-419", "es-ES", "en", "en-US", "en-GB")
    for lang in preferred_langs:
        for track in tracks:
            if track.get("lang_code") == lang:
                return track
    return tracks[0]


def is_youtube_rate_limited(message: str) -> bool:
    lowered = message.lower()
    return "429" in lowered or "too many requests" in lowered


def is_transient_caption_error(message: str) -> bool:
    lowered = message.lower()
    if is_youtube_rate_limited(message):
        return True
    if HTTP_5XX_RE.search(lowered):
        return True
    transient_tokens = (
        "timeout",
        "timed out",
        "temporarily unavailable",
        "connection reset",
        "network error",
        "http 500",
        "http 502",
        "http 503",
        "http 504",
    )
    return any(token in lowered for token in transient_tokens)


def is_no_subtitles_message(message: str) -> bool:
    lowered = message.lower()
    no_subs_tokens = (
        "no subtitles",
        "no automatic captions",
        "subtitles for the requested languages",
        "did not match any language",
    )
    return any(token in lowered for token in no_subs_tokens)


def normalize_caption_error(message: str) -> str:
    compact = re.sub(r"\s+", " ", message).strip()
    if compact.startswith("youtube_rate_limited_429:") or compact.startswith(
        "youtube_captions_fetch_failed:"
    ):
        return compact
    if is_youtube_rate_limited(compact):
        return f"youtube_rate_limited_429: {compact}"
    return f"youtube_captions_fetch_failed: {compact}"


def caption_retry_sleep_seconds(attempt: int) -> float:
    base_delay = min(32.0, 2.0 * (2 ** (attempt - 1)))
    jitter = random.uniform(0.8, 1.2)
    return max(0.1, base_delay * jitter)


def http_get_text_with_caption_retry(url: str, *, stage: str, timeout: int = 30) -> str:
    last_error: StageError | None = None
    for attempt in range(1, 6):
        try:
            return http_get_text(url, stage=stage, timeout=timeout)
        except StageError as exc:
            last_error = exc
            if attempt >= 5 or not is_transient_caption_error(exc.message):
                break
            time.sleep(caption_retry_sleep_seconds(attempt))
    if last_error is None:
        raise StageError(stage, "youtube_captions_fetch_failed: error desconocido")
    raise StageError(stage, normalize_caption_error(last_error.message))


def fetch_timedtext_transcript(video_id: str) -> str | None:
    list_url = f"{YOUTUBE_TIMEDTEXT_BASE}?{urlencode({'type': 'list', 'v': video_id})}"
    list_payload = http_get_text_with_caption_retry(list_url, stage="captions.list")

    track = select_caption_track(list_payload)
    if not track:
        return None

    params: dict[str, str] = {
        "v": video_id,
        "lang": track["lang_code"],
        "fmt": "json3",
    }
    if track.get("kind"):
        params["kind"] = track["kind"]
    if track.get("name"):
        params["name"] = track["name"]

    transcript_url = f"{YOUTUBE_TIMEDTEXT_BASE}?{urlencode(params)}"
    try:
        payload = http_get_text_with_caption_retry(transcript_url, stage="captions.download")
        data = json.loads(payload)
    except StageError as exc:
        raise StageError(exc.stage, normalize_caption_error(exc.message))
    except json.JSONDecodeError as exc:
        raise StageError("captions.download", normalize_caption_error(f"JSON invalido: {exc}"))

    pieces: list[str] = []
    for event in data.get("events", []):
        segs = event.get("segs")
        if not isinstance(segs, list):
            continue
        text = "".join(seg.get("utf8", "") for seg in segs if isinstance(seg, dict))
        text = html.unescape(text).replace("\n", " ").strip()
        if text:
            pieces.append(re.sub(r"\s+", " ", text))

    cleaned = clean_transcript_text("\n".join(pieces))
    return cleaned or None


def extract_vtt_transcript(vtt_payload: str) -> str | None:
    pieces: list[str] = []
    for raw_line in vtt_payload.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        if line == "WEBVTT":
            continue
        if line.startswith(("Kind:", "Language:", "NOTE")):
            continue
        if "-->" in line:
            continue
        if line.isdigit():
            continue
        # Elimina tags VTT/HTML (<c>, <i>, etc.) y normaliza espacios.
        text = re.sub(r"<[^>]+>", "", line)
        text = html.unescape(text).strip()
        if not text:
            continue
        text = re.sub(r"\s+", " ", text)
        if pieces and pieces[-1] == text:
            continue
        pieces.append(text)
    cleaned = clean_transcript_text("\n".join(pieces))
    return cleaned or None


def choose_best_subtitle_file(candidates: list[Path]) -> Path:
    lang_tokens = (".es-419.", ".es-es.", ".es.", ".en-us.", ".en-gb.", ".en.")

    def rank(path: Path) -> tuple[int, int, str]:
        name = path.name.lower()
        lang_rank = len(lang_tokens)
        for idx, token in enumerate(lang_tokens):
            if token in name:
                lang_rank = idx
                break
        size_rank = -path.stat().st_size
        return (lang_rank, size_rank, name)

    return min(candidates, key=rank)


def run_caption_subprocess_with_retry(cmd: list[str], *, stage: str, timeout: int):
    last_error: StageError | None = None
    for attempt in range(1, 6):
        try:
            return run_subprocess(cmd, stage=stage, timeout=timeout)
        except StageError as exc:
            last_error = exc
            if attempt >= 5 or not is_transient_caption_error(exc.message):
                break
            time.sleep(caption_retry_sleep_seconds(attempt))
    if last_error is None:
        raise StageError(stage, "youtube_captions_fetch_failed: error desconocido")
    raise StageError(stage, normalize_caption_error(last_error.message))


def fetch_ytdlp_subtitle_transcript(
    video_id: str,
    *,
    cookies_from_browser: str | None = None,
    cookies_path: str | None = None,
) -> str | None:
    ytdlp_bin = shutil.which("yt-dlp")
    if not ytdlp_bin:
        return None

    video_url = f"https://www.youtube.com/watch?v={video_id}"
    with tempfile.TemporaryDirectory(prefix="y2md_subs_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        output_template = tmp_path / f"{video_id}.%(id)s.%(ext)s"
        cmd = [
            ytdlp_bin,
            "--skip-download",
            "--quiet",
            "--no-warnings",
            "--write-auto-subs",
            "--write-subs",
            "--sub-langs",
            "es.*,es,en.*,en",
            "--sub-format",
            "vtt",
        ]
        if cookies_from_browser:
            cmd.extend(["--cookies-from-browser", cookies_from_browser])
        elif cookies_path:
            cookies_file = Path(cookies_path)
            if not cookies_file.exists():
                raise StageError(
                    "captions.ytdlp",
                    normalize_caption_error(f"cookies file no existe: {cookies_path}"),
                )
            cmd.extend(["--cookies", str(cookies_file)])

        cmd.extend(["-o", str(output_template), video_url])
        try:
            run_caption_subprocess_with_retry(cmd, stage="captions.ytdlp", timeout=180)
        except StageError as exc:
            if is_no_subtitles_message(exc.message):
                return None
            raise

        vtt_candidates = sorted(tmp_path.glob("*.vtt"))
        if not vtt_candidates:
            return None

        best_vtt = choose_best_subtitle_file(vtt_candidates)
        vtt_payload = best_vtt.read_text(encoding="utf-8", errors="replace")
        return extract_vtt_transcript(vtt_payload)


def fetch_youtube_transcript(
    video_id: str,
    *,
    cookies_from_browser: str | None = None,
    cookies_path: str | None = None,
) -> str | None:
    timedtext_error: StageError | None = None

    try:
        timedtext_transcript = fetch_timedtext_transcript(video_id)
        if timedtext_transcript:
            return timedtext_transcript
    except StageError as exc:
        timedtext_error = exc

    try:
        ytdlp_transcript = fetch_ytdlp_subtitle_transcript(
            video_id,
            cookies_from_browser=cookies_from_browser,
            cookies_path=cookies_path,
        )
        if ytdlp_transcript:
            return ytdlp_transcript
    except StageError as exc:
        if timedtext_error is not None:
            combined = f"{timedtext_error.message}; ytdlp_fallback_failed: {exc.message}"
            raise StageError("captions", normalize_caption_error(combined))
        raise

    if timedtext_error is not None:
        raise timedtext_error
    return None


def get_whisper_bin() -> str:
    env_bin = os.getenv("WHISPER_CPP_BIN", "").strip()
    if env_bin:
        return env_bin
    for candidate in ("whisper-cli", "whisper"):
        path = shutil.which(candidate)
        if path:
            return path
    raise StageError(
        "asr_setup",
        "No se encontró binario de whisper.cpp (usa WHISPER_CPP_BIN o instala whisper-cli).",
    )


def get_whisper_model_path() -> str:
    model_path = os.getenv("WHISPER_CPP_MODEL", "").strip()
    if not model_path:
        raise StageError("asr_setup", "Falta WHISPER_CPP_MODEL para fallback ASR.")
    if not Path(model_path).exists():
        raise StageError("asr_setup", f"Modelo WHISPER_CPP_MODEL no existe: {model_path}")
    return model_path


def run_subprocess(cmd: list[str], *, stage: str, timeout: int):
    try:
        completed = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise StageError(stage, f"Timeout ejecutando: {' '.join(cmd)}")

    if completed.returncode != 0:
        out = ((completed.stderr or "") + "\n" + (completed.stdout or "")).strip()
        # Queremos el FINAL (tail) porque ahí suele estar el motivo real del fallo.
        if len(out) > 800:
            out = "..." + out[-800:]
        raise StageError(stage, out or f"Comando falló con exit {completed.returncode}")

    return completed
def transcribe_with_asr(video_id: str) -> str:
    ytdlp_bin = shutil.which("yt-dlp")
    if not ytdlp_bin:
        raise StageError("asr_setup", "yt-dlp no está en PATH.")

    whisper_bin = get_whisper_bin()
    model_path = get_whisper_model_path()
    video_url = f"https://www.youtube.com/watch?v={video_id}"

    with tempfile.TemporaryDirectory(prefix="y2md_asr_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        audio_pattern = tmp_path / "audio.%(ext)s"
        run_subprocess(
            [
                ytdlp_bin,
                "-f",
                "bestaudio/best",
                "--no-playlist",
                "--quiet",
                "--no-warnings",
                "-o",
                str(audio_pattern),
                video_url,
            ],
            stage="asr_download",
            timeout=900,
        )

        audio_candidates = sorted(tmp_path.glob("audio.*"))
        if not audio_candidates:
            raise StageError("asr_download", "yt-dlp no produjo archivo de audio.")
        audio_file = audio_candidates[0]
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise StageError("asr_convert", "ffmpeg no está en PATH (necesario para convertir webm->wav).")

        wav_file = tmp_path / "audio.wav"
        run_subprocess(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostats",
                "-y",
                "-i",
                str(audio_file),
                "-ar",
                "16000",
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(wav_file),
            ],
            stage="asr_convert",
            timeout=300,
        )

        if not wav_file.exists():
            # Lista archivos para depurar rápidamente
            files = ", ".join(sorted(x.name for x in tmp_path.iterdir()))
            raise StageError("asr_convert", f"ffmpeg no generó audio.wav. Archivos en tmp: {files}")
            raise StageError("asr_convert", "ffmpeg no generó audio.wav.")


        out_prefix = tmp_path / "whisper_output"
        completed = run_subprocess(
            [
                whisper_bin,
                "-m",
                model_path,
                "-f",
                str(wav_file),
                "-otxt",
                "-of",
                str(out_prefix),
            ],
            stage="asr_transcribe",
            timeout=3600,
        )

        # whisper.cpp debería generar <out_prefix>.txt, pero algunas builds pueden ignorar -of
        # o escribir con un basename distinto. Hacemos fallback a cualquier .txt generado en tmp_dir.
        transcript_path = out_prefix.with_suffix(".txt")
        if not transcript_path.exists():
            txt_candidates = sorted(p for p in tmp_path.glob("*.txt") if p.is_file())
            # Preferencias: exact match, luego por basename del audio, luego único candidato.
            preferred = [
                tmp_path / f"{out_prefix.name}.txt",
                tmp_path / f"{audio_file.stem}.txt",
            ]
            for cand in preferred:
                if cand.exists():
                    transcript_path = cand
                    break
            else:
                if len(txt_candidates) == 1:
                    transcript_path = txt_candidates[0]
                elif len(txt_candidates) > 1:
                    # intenta elegir el más grande (suele ser la transcripción)
                    transcript_path = max(txt_candidates, key=lambda p: p.stat().st_size)

        if not transcript_path.exists():
            # Debug: lista archivos generados + primer trozo de stdout/stderr
            files = ", ".join(sorted(p.name for p in tmp_path.iterdir()))
            dbg = ""
            if completed is not None:
                out = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
                if out:
                    if len(out) > 400:
                        out = out[:400] + "..."
                    dbg = f" Output: {out}"
            raise StageError("asr_transcribe", f"whisper.cpp no generó salida .txt. Archivos en tmp: {files}.{dbg}")

        transcript = transcript_path.read_text(encoding="utf-8", errors="replace")

    cleaned = clean_transcript_text(transcript)
    if not cleaned:
        raise StageError("asr_transcribe", "transcripción ASR vacía.")
    return cleaned


def fetch_video_records(video_ids: list[str]) -> list[dict]:
    by_id: dict[str, dict] = {}

    for chunk in batched(video_ids, 50):
        data = yt_get(
            "videos",
            {"part": "snippet", "id": ",".join(chunk), "maxResults": "50"},
            stage="videos",
        )
        for item in data.get("items", []):
            vid = item.get("id", "")
            snippet = item.get("snippet", {}) if isinstance(item.get("snippet", {}), dict) else {}
            tags = snippet.get("tags")
            if not isinstance(tags, list):
                tags = []
            by_id[vid] = {
                "video_id": vid,
                "publishedAt": snippet.get("publishedAt", "") or "",
                "title": snippet.get("title"),
                "description": snippet.get("description"),
                "tags": tags,
                "error_reason": None,
            }

    records: list[dict] = []
    for vid in video_ids:
        if vid in by_id:
            records.append(by_id[vid])
        else:
            records.append(
                {
                    "video_id": vid,
                    "publishedAt": "",
                    "title": None,
                    "description": None,
                    "tags": [],
                    "error_reason": "video not found in videos.list",
                }
            )

    records.sort(
        key=lambda rec: parse_published_at_sort_key(rec.get("publishedAt", ""), rec["video_id"])
    )
    return records


def list_ok_video_ids(manifest_path: Path) -> set[str]:
    ok_ids: set[str] = set()
    if not manifest_path.exists():
        return ok_ids

    for raw in manifest_path.read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if entry.get("status") == "ok" and entry.get("video_id"):
            ok_ids.add(entry["video_id"])

    return ok_ids


def append_manifest_line(
    manifest_path: Path,
    *,
    video_id: str,
    status: str,
    transcript_source: str,
    run_id: str,
    error_reason: str | None,
    generated_files: list[str] | None = None,
) -> None:
    payload = {
        "video_id": video_id,
        "status": status,
        "transcript_source": transcript_source,
        "generated_files": generated_files or [],
        "error_reason": error_reason,
        "run_id": run_id,
        "timestamp": now_ts(),
    }
    with manifest_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=True) + "\n")


def ensure_output_artifacts(out_dir: Path) -> None:
    videos_dir = out_dir / "videos"
    all_in_one_path = out_dir / "All-in-one.md"
    videos_dir.mkdir(parents=True, exist_ok=True)
    if not all_in_one_path.exists():
        all_in_one_path.write_text("", encoding="utf-8")


def has_required_metadata(record: dict) -> tuple[bool, str | None]:
    if record.get("error_reason"):
        return (False, str(record["error_reason"]))
    if record.get("title") is None:
        return (False, "missing_title")
    if record.get("description") is None:
        return (False, "missing_description")
    if not isinstance(record.get("tags"), list):
        return (False, "missing_tags")
    return (True, None)


def main() -> int:
    args = parse_args()
    start_time = time.monotonic()
    cookies_from_browser = args.cookies_from_browser.strip() or None
    cookies_path = args.cookies.strip() or None
    if cookies_from_browser:
        cookies_path = None
    out_dir = Path(args.out)
    ensure_output_artifacts(out_dir)
    ensure_out_dir(out_dir)
    write_summary(out_dir, "STARTED", "init", "run started")
    manifest_path = out_dir / "manifest.jsonl"
    videos_dir = out_dir / "videos"

    ok_ids = list_ok_video_ids(manifest_path)
    run_id = uuid4().hex

    try:
        uploads_playlist_id = resolve_uploads_playlist_id(args.channel)
        all_video_ids = list_all_video_ids(uploads_playlist_id)
    except StageError as exc:
        write_summary(out_dir, "FAIL", exc.stage, exc.message)
        append_run_error(out_dir, exc.stage, exc.message)
        print(f"error: {exc.message}")
        return 1
    except Exception as exc:
        write_summary(out_dir, "FAIL", "unknown", str(exc))
        append_run_error(out_dir, "unknown", str(exc))
        print(f"error: {exc}")
        return 1

    if args.force:
        pending_video_ids = list(all_video_ids)
    else:
        pending_video_ids = [vid for vid in all_video_ids if vid not in ok_ids]

    try:
        records = fetch_video_records(all_video_ids)
    except StageError as exc:
        # Si falla tras listar IDs, registrar 1 línea error por cada vídeo nuevo pendiente.
        for vid in pending_video_ids:
            append_manifest_line(
                manifest_path,
                video_id=vid,
                status="error",
                transcript_source="none",
                run_id=run_id,
                error_reason=f"metadata_fetch_failed: {exc.message}",
                generated_files=[],
            )
        regenerate_all_in_one(out_dir, all_video_ids)
        write_summary(
            out_dir,
            "FAIL",
            exc.stage,
            exc.message,
            extra={
                "total_videos": len(all_video_ids),
                "nuevos": len(pending_video_ids),
                "ya_ok": len(all_video_ids) - len(pending_video_ids),
                "ok": 0,
                "error": len(pending_video_ids),
            },
        )
        print(f"error: {exc.message}")
        return 1
    except Exception as exc:
        for vid in pending_video_ids:
            append_manifest_line(
                manifest_path,
                video_id=vid,
                status="error",
                transcript_source="none",
                run_id=run_id,
                error_reason=f"metadata_fetch_failed: {exc}",
                generated_files=[],
            )
        regenerate_all_in_one(out_dir, all_video_ids)
        write_summary(
            out_dir,
            "FAIL",
            "videos",
            str(exc),
            extra={
                "total_videos": len(all_video_ids),
                "nuevos": len(pending_video_ids),
                "ya_ok": len(all_video_ids) - len(pending_video_ids),
                "ok": 0,
                "error": len(pending_video_ids),
            },
        )
        print(f"error: {exc}")
        return 1

    nuevos = 0
    ok_count = 0
    error_count = 0
    transcript_counts = {"youtube": 0, "asr": 0, "none": 0}
    transcript_issue_counts = {"errors": 0, "rate_limited_429": 0}
    video_errors: list[tuple[str, str]] = []

    for record in records:
        video_id = record["video_id"]
        if not args.force and video_id in ok_ids:
            continue

        nuevos += 1
        is_ok, reason = has_required_metadata(record)
        if not is_ok:
            append_manifest_line(
                manifest_path,
                video_id=video_id,
                status="error",
                transcript_source="none",
                run_id=run_id,
                error_reason=reason,
                generated_files=[],
            )
            transcript_counts["none"] += 1
            video_errors.append((video_id, reason or "missing_metadata"))
            error_count += 1
            continue

        transcript_source = "none"
        transcript_text = ""
        transcript_error: str | None = None
        youtube_transcript: str | None = None
        try:
            youtube_transcript = fetch_youtube_transcript(
                video_id,
                cookies_from_browser=cookies_from_browser,
                cookies_path=cookies_path,
            )
        except StageError as exc:
            transcript_source = "youtube"
            transcript_error = normalize_caption_error(exc.message)

        if youtube_transcript:
            transcript_source = "youtube"
            transcript_text = youtube_transcript
        else:
            if args.no_asr:
                if transcript_error is None:
                    transcript_source = "none"
                else:
                    transcript_source = "youtube"
            else:
                try:
                    transcript_text = transcribe_with_asr(video_id)
                    transcript_source = "asr"
                    transcript_error = None
                except StageError as exc:
                    if transcript_error is None:
                        transcript_source = "none"
                        transcript_error = f"transcript_unavailable: {exc.message}"
                    else:
                        transcript_source = "youtube"
                        transcript_error = f"{transcript_error}; asr_fallback_failed: {exc.message}"

        generated_files: list[str] = []
        status = "ok"
        if transcript_error is None:
            generated_path = write_video_markdown(
                videos_dir,
                video_id=video_id,
                title=record.get("title"),
                description=record.get("description"),
                transcript=transcript_text,
            )
            generated_files = [generated_path]
            ok_count += 1
        else:
            status = "error"
            transcript_issue_counts["errors"] += 1
            if "youtube_rate_limited_429:" in transcript_error:
                transcript_issue_counts["rate_limited_429"] += 1
            video_errors.append((video_id, transcript_error))
            error_count += 1

        transcript_counts[transcript_source] += 1
        append_manifest_line(
            manifest_path,
            video_id=video_id,
            status=status,
            transcript_source=transcript_source,
            run_id=run_id,
            error_reason=transcript_error,
            generated_files=generated_files,
        )

    ordered_video_ids = [rec["video_id"] for rec in records]
    regenerate_all_in_one(out_dir, ordered_video_ids)

    totals = {
        "total_videos": len(records),
        "nuevos": nuevos,
        "ya_ok": len(records) - nuevos,
        "ok": ok_count,
        "error": error_count,
    }
    duration_seconds = int(time.monotonic() - start_time)
    write_phase4_summary(
        out_dir,
        totals=totals,
        transcript_counts=transcript_counts,
        transcript_issue_counts=transcript_issue_counts,
        video_errors=video_errors,
        duration_seconds=duration_seconds,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
