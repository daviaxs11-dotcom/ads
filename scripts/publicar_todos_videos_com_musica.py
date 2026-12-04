#!/usr/bin/env python3
import os
import sys
import json
import time
import hashlib
import subprocess
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import Counter

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
os.chdir(BASE)

from modules.db import query, product, setting, update_publication, run
from modules.integrations import get_integration
from modules.music_library import select_music
from modules.meta import (
    publish_instagram_reel, _public_image_url, _token, _version
)
from modules.youtube import publish_youtube_video, VIDEOS_DIR

DATA = BASE / "data"
VIDEOS = Path(VIDEOS_DIR).resolve()
OUTPUT = VIDEOS / "bulk_music_20261130"
STATE_FILE = DATA / "lote_todos_videos_musica_20261130.json"
LOCK_FILE = DATA / "lote_todos_videos_musica_20261130.lock"

EXCLUDE_IDS = {1077, 1078}
IG_MAX_PER_RUN = 40
YT_MAX_PER_PACIFIC_DAY = 80


def save_state():
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(STATE, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    os.replace(tmp, STATE_FILE)


def probe(path):
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration:stream=codec_type,codec_name",
            "-of", "json", str(path)
        ],
        capture_output=True, text=True, timeout=30
    )
    if result.returncode != 0:
        raise RuntimeError("FFprobe não conseguiu ler: " + str(path))

    data = json.loads(result.stdout or "{}")
    streams = data.get("streams", [])
    duration = float(data.get("format", {}).get("duration") or 0)

    if not any(s.get("codec_type") == "video" for s in streams):
        raise RuntimeError("O arquivo não contém vídeo.")

    return {
        "audio": any(s.get("codec_type") == "audio" for s in streams),
        "duration": duration,
    }


def choose_track(task, prod):
    raw = task.get("music_recommendation")

    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except Exception:
            raw = None

    channel = task["channel"]

    if isinstance(raw, dict):
        if isinstance(raw.get(channel), dict):
            return select_music(raw, [channel])
        if any(k in raw for k in ("genre", "mood", "search_terms")):
            return select_music({channel: raw}, [channel])

    text = " ".join(str(prod.get(k) or "") for k in (
        "title", "category", "description"
    )).lower()

    if any(w in text for w in (
        "moda", "fashion", "roupa", "vestido", "sapato",
        "bolsa", "desfile", "acessorio"
    )):
        terms = "fashion runway cat walk elegante desfile upbeat"
    elif any(w in text for w in (
        "casa", "decoracao", "decoração", "jardim", "moveis", "móveis"
    )):
        terms = "chill guitar tropical house relax suave tranquilo"
    elif any(w in text for w in (
        "beleza", "perfume", "cosmetico", "cosmético", "maquiagem"
    )):
        terms = "chill electronic dance sofisticado elegante moderno"
    elif any(w in text for w in (
        "infantil", "brinquedo", "bebe", "bebê", "crianca", "criança"
    )):
        terms = "happy upbeat tropical house alegre animado"
    elif any(w in text for w in (
        "eletronico", "eletrônico", "tecnologia", "fone", "celular"
    )):
        terms = "uplifting tropical house electronic energetic"
    else:
        terms = "happy upbeat tropical house energia alegre"

    return select_music({
        channel: {
            "genre": terms,
            "mood": terms,
            "search_terms": terms,
        }
    }, [channel])


def prepare_video(task, prod):
    source = Path(task["source_path"]).resolve()
    info = probe(source)

    if info["audio"]:
        return source, "Áudio já existente"

    if info["duration"] <= 2:
        raise RuntimeError("Duração do vídeo inválida para adicionar música.")

    track = choose_track(task, prod)
    music_path = Path(track["path"]).resolve()

    digest = hashlib.sha256(str(source).encode()).hexdigest()[:12]
    OUTPUT.mkdir(parents=True, exist_ok=True)
    destination = OUTPUT / f"{source.stem}_{digest}_music.mp4"
    temporary = destination.with_suffix(".tmp.mp4")

    if destination.is_file():
        try:
            if probe(destination)["audio"]:
                return destination, track["name"]
        except Exception:
            destination.unlink(missing_ok=True)

    duration = info["duration"]
    fade_start = max(0, duration - 2)
    fade_duration = min(2, duration)

    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(source),
        "-stream_loop", "-1", "-i", str(music_path),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "128k",
        "-ar", "48000", "-ac", "2",
        "-af",
        f"volume=0.18,afade=t=in:st=0:d=1,"
        f"afade=t=out:st={fade_start}:d={fade_duration}",
        "-t", f"{duration:.3f}",
        "-movflags", "+faststart",
        str(temporary),
    ]

    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=600
        )
        if result.returncode != 0:
            raise RuntimeError(
                "FFmpeg: " + (result.stderr or "falha desconhecida")[-1500:]
            )
        if not temporary.is_file() or not probe(temporary)["audio"]:
            raise RuntimeError("O MP4 final não passou na verificação de áudio.")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)

    return destination, track["name"]


def instagram_remaining():
    token = _token()
    ig_cfg = get_integration("Meta", 1) or {}
    ig_id = ig_cfg.get("instagram_user_id") or setting("meta_ig_user_id")
    if not token or not ig_id:
        raise RuntimeError("Token ou ID profissional do Instagram não configurado.")

    url = f"https://graph.facebook.com/{_version()}/{ig_id}/content_publishing_limit"
    response = requests_get(url, token)
    data = response.get("data") or []

    if not data:
        raise RuntimeError(
            "A Meta não retornou o uso do limite de publicação do Instagram."
        )

    item = data[0]
    config = item.get("config") or {}
    usage = item.get("quota_usage")
    total = item.get("quota_total") or config.get("quota_total") or 100

    if usage is None:
        raise RuntimeError(
            "A resposta da Meta não informou quota_usage; envio pausado por segurança."
        )

    return max(0, int(total) - int(usage) - 2)


def requests_get(url, token):
    import requests
    response = requests.get(
        url, params={"access_token": token}, timeout=30
    )
    try:
        payload = response.json()
    except Exception:
        response.raise_for_status()
        raise RuntimeError("Resposta inválida da Meta.")
    if not response.ok or payload.get("error"):
        raise RuntimeError(str(payload.get("error") or response.status_code))
    return payload


def is_limit_error(exc):
    value = str(exc).lower()
    return any(word in value for word in (
        "limit", "limite", "quota", "too many",
        "uploadlimitexceeded", "dailyLimitExceeded",
        "quotaExceeded", "2207042"
    ))


def fail_task(task, exc, uncertain=False):
    task["status"] = "incerto" if uncertain else "falha"
    task["error"] = str(exc)[:1500]
    task["updated_at"] = datetime.now().isoformat(timespec="seconds")
    save_state()

    if not uncertain:
        update_publication(
            task["id"], "Falha", error=str(exc)[:1500]
        )

    print(
        f"  #{task['id']} {task['channel']}: "
        f"{'RESULTADO INCERTO' if uncertain else 'FALHA'} - {exc}"
    )


def mark_published(task, external_id, media_path, music_name):
    task["status"] = "publicado"
    task["external_id"] = str(external_id)
    task["published_at"] = datetime.now().isoformat(timespec="seconds")
    task["published_media_path"] = str(media_path)
    task["music"] = music_name
    save_state()

    update_publication(
        task["id"], "Publicado", external_id=str(external_id)
    )
    run(
        "UPDATE publications SET media_path=?,media_type='video' WHERE id=?",
        (str(media_path), task["id"])
    )

    print(
        f"  #{task['id']} {task['channel']}: PUBLICADO "
        f"| música: {music_name} | ID: {external_id}"
    )


def prepare_instagram_url(media_path, product_id):
    url = _public_image_url(str(media_path), product_id)
    import requests
    response = requests.get(url, stream=True, timeout=40)
    try:
        if response.status_code != 200:
            raise RuntimeError(
                f"URL pública do vídeo retornou HTTP {response.status_code}."
            )
    finally:
        response.close()


def process_instagram():
    pending = [
        t for t in STATE["tasks"]
        if t["channel"] == "Instagram" and t["status"] == "pendente"
    ]
    if not pending:
        print("\nInstagram: nenhum vídeo pendente.")
        return

    try:
        remaining = instagram_remaining()
    except Exception as exc:
        print("\nInstagram pausado na consulta de limite:", exc)
        return

    amount = min(IG_MAX_PER_RUN, remaining, len(pending))
    print(f"\nInstagram: {len(pending)} pendentes; limite disponível: {remaining}.")
    print(f"Este lote tentará até {amount} Reels.")

    if amount <= 0:
        return

    for task in pending[:amount]:
        try:
            prod = product(task["product_id"])
            if not prod:
                raise RuntimeError("Produto não encontrado no banco.")

            media, music_name = prepare_video(task, prod)
            prepare_instagram_url(media, task["product_id"])
        except Exception as exc:
            fail_task(task, exc)
            continue

        task["status"] = "enviando"
        save_state()

        try:
            external = publish_instagram_reel(
                task.get("caption") or prod.get("title") or "KedaStore",
                str(media),
                task["product_id"],
            )
            if not external:
                raise RuntimeError("Instagram não retornou o ID da publicação.")
        except Exception as exc:
            if is_limit_error(exc):
                task["status"] = "pendente"
                task["error"] = str(exc)[:1500]
                save_state()
                print("Instagram atingiu um limite. Lote pausado.")
                break
            uncertain = isinstance(exc, (TimeoutError,))
            try:
                import requests
                uncertain = uncertain or isinstance(
                    exc, (requests.Timeout, requests.ConnectionError)
                )
            except Exception:
                pass
            fail_task(task, exc, uncertain=uncertain)
            if uncertain:
                print("Envio incerto; interrompendo Instagram para evitar duplicação.")
                break
            continue

        mark_published(task, external, media, music_name)
        time.sleep(2)


def process_youtube():
    pending = [
        t for t in STATE["tasks"]
        if t["channel"] == "YouTube" and t["status"] == "pendente"
    ]
    if not pending:
        print("\nYouTube: nenhum vídeo pendente.")
        return

    today_pt = datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    counts = STATE.setdefault("youtube_daily_uploaded", {})
    used = int(counts.get(today_pt, 0))
    remaining = max(0, YT_MAX_PER_PACIFIC_DAY - used)
    amount = min(remaining, len(pending))

    print(
        f"\nYouTube: {len(pending)} pendentes; "
        f"{used} envios contabilizados hoje no horário do Pacífico."
    )
    print(f"Este lote tentará até {amount} vídeos. Privacidade: PUBLIC.")

    if amount <= 0:
        print("Limite diário conservador atingido. Retome após a virada da cota.")
        return

    for task in pending[:amount]:
        try:
            prod = product(task["product_id"])
            if not prod:
                raise RuntimeError("Produto não encontrado no banco.")

            media, music_name = prepare_video(task, prod)
        except Exception as exc:
            fail_task(task, exc)
            continue

        task["status"] = "enviando"
        save_state()

        try:
            result = publish_youtube_video(
                str(media),
                prod.get("title") or "Vídeo KedaStore",
                task.get("caption") or "",
            )
            external, privacy = result
            if not external:
                raise RuntimeError("YouTube não retornou o ID do vídeo.")
        except Exception as exc:
            if is_limit_error(exc):
                task["status"] = "pendente"
                task["error"] = str(exc)[:1500]
                save_state()
                print("Cota/limite do YouTube atingido. Lote pausado.")
                break
            uncertain = isinstance(exc, (TimeoutError,))
            try:
                import requests
                uncertain = uncertain or isinstance(
                    exc, (requests.Timeout, requests.ConnectionError)
                )
            except Exception:
                pass
            fail_task(task, exc, uncertain=uncertain)
            if uncertain:
                print("Envio incerto; interrompendo YouTube para evitar duplicação.")
                break
            continue

        counts[today_pt] = int(counts.get(today_pt, 0)) + 1
        mark_published(task, external, media, music_name)
        time.sleep(2)


def print_summary():
    counts = Counter(
        (t["channel"], t["status"]) for t in STATE["tasks"]
    )
    print("\n===== RESUMO DO LOTE =====")
    for channel in ("Instagram", "YouTube"):
        print(f"\n{channel}:")
        for status in ("pendente", "publicado", "falha", "incerto"):
            print(f"  {status}: {counts[(channel, status)]}")

    print("\nRelatório:", STATE_FILE)


# Reserva exclusiva para impedir duas execuções simultâneas.
try:
    fd = os.open(
        LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
    )
except FileExistsError:
    print("Já existe uma execução ativa ou um bloqueio anterior:")
    print(LOCK_FILE)
    sys.exit(2)

os.write(fd, f"PID {os.getpid()} | {datetime.now().isoformat()}".encode())
os.close(fd)

try:
    DATA.mkdir(exist_ok=True)

    if STATE_FILE.exists():
        STATE = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        for task in STATE["tasks"]:
            if task["status"] == "enviando":
                task["status"] = "incerto"
                task["error"] = (
                    "Processo interrompido durante o envio. "
                    "Confira a plataforma antes de repetir."
                )
        save_state()
    else:
        rows = query("""
            SELECT * FROM publications
            WHERE channel IN ('Instagram', 'YouTube')
              AND media_path IS NOT NULL
            ORDER BY channel, id
        """)

        tasks = []
        seen = set()
        missing = 0
        skipped_running = 0

        for row in rows:
            pid = int(row["id"])
            if pid in EXCLUDE_IDS:
                continue
            if row["status"] == "Publicando":
                skipped_running += 1
                continue

            source = Path(row["media_path"]).expanduser()
            if not source.is_absolute():
                source = BASE / source
            source = source.resolve()

            if source.suffix.lower() != ".mp4":
                continue
            if not source.is_file():
                missing += 1
                continue

            key = (row["channel"], str(source))
            if key in seen:
                continue
            seen.add(key)

            tasks.append({
                "id": pid,
                "channel": row["channel"],
                "product_id": int(row["product_id"]),
                "caption": row.get("caption") or "",
                "source_path": str(source),
                "music_recommendation": row.get("music_recommendation"),
                "status": "pendente",
                "status_before": row["status"],
                "external_id_before": row.get("external_id"),
            })

        STATE = {
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "note": "Lote único autorizado: Instagram e YouTube; Facebook excluído.",
            "excluded_publications": sorted(EXCLUDE_IDS),
            "missing_mp4_files_skipped": missing,
            "publicando_skipped": skipped_running,
            "youtube_daily_uploaded": {"2026-11-30": 1},
            "tasks": tasks,
        }
        save_state()

    print("=== LOTE GERAL DE VÍDEOS COM MÚSICA ===")
    print("Vídeos na fila:", len(STATE["tasks"]))
    print("MP4s originais preservados; cópias com música em:", OUTPUT)
    print("Facebook: DESATIVADO")
    print("Instagram: ATIVADO")
    print("YouTube: ATIVADO | privacidade configurada: public")

    process_instagram()
    process_youtube()
    print_summary()

finally:
    LOCK_FILE.unlink(missing_ok=True)
