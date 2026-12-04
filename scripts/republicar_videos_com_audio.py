#!/usr/bin/env python3
from pathlib import Path
from datetime import datetime
import json
import os
import subprocess
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from modules import db
from modules.meta import publish_page_video, publish_instagram_reel
from modules.youtube import publish_youtube_video

# Lote único autorizado: não ampliar esta lista automaticamente.
BATCH = [
    {"id": 1075, "channel": "Facebook", "product_id": 248},
    {"id": 1077, "channel": "Instagram", "product_id": 248},
    {"id": 1078, "channel": "YouTube", "product_id": 248},
]

LOCK = BASE / "data" / "republication_audio_batch_20261130.lock"
REPORT = BASE / "data" / "republication_audio_batch_20261130.json"


def has_audio(path):
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-select_streams", "a",
            "-show_entries", "stream=codec_type",
            "-of", "csv=p=0", str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.returncode == 0 and bool(result.stdout.strip())


def prepare_batch():
    prepared = []

    for item in BATCH:
        row = db.publication_for_approval(item["id"])

        if not row:
            raise RuntimeError(f"Publicação #{item['id']} não encontrada.")

        if row.get("channel") != item["channel"]:
            raise RuntimeError(
                f"Canal inesperado na publicação #{item['id']}: "
                f"{row.get('channel')!r}."
            )

        if int(row.get("product_id") or 0) != item["product_id"]:
            raise RuntimeError(
                f"Produto inesperado na publicação #{item['id']}."
            )

        if row.get("media_type") != "video":
            raise RuntimeError(
                f"Publicação #{item['id']} não está marcada como vídeo."
            )

        video = Path(row.get("media_path") or "").expanduser()
        if not video.is_absolute():
            video = BASE / video
        video = video.resolve()

        if not video.is_file() or video.suffix.lower() != ".mp4":
            raise RuntimeError(
                f"MP4 ausente ou inválido na publicação #{item['id']}: {video}"
            )

        if not has_audio(video):
            raise RuntimeError(
                f"O vídeo da publicação #{item['id']} não contém áudio."
            )

        product = db.product(item["product_id"])
        if not product:
            raise RuntimeError(f"Produto #{item['product_id']} não encontrado.")

        prepared.append({
            **item,
            "row": row,
            "video": video,
            "product": product,
        })

    return prepared


def publish(item):
    row = item["row"]
    caption = row.get("caption") or ""
    video = str(item["video"])
    product = item["product"]

    if item["channel"] == "Facebook":
        external_id = publish_page_video(caption, video)

    elif item["channel"] == "Instagram":
        external_id = publish_instagram_reel(
            caption, video, item["product_id"]
        )

    elif item["channel"] == "YouTube":
        external_id, privacy = publish_youtube_video(
            video,
            product.get("title") or "Vídeo KedaStore",
            caption,
        )
        print(f"  Privacidade configurada no YouTube: {privacy}")

    else:
        raise RuntimeError(f"Canal não autorizado: {item['channel']}")

    if not external_id:
        raise RuntimeError(
            f"A plataforma não retornou ID externo para #{item['id']}."
        )

    db.update_publication(
        item["id"],
        "Publicado",
        external_id=str(external_id),
        error=None,
    )

    return str(external_id)


def main():
    print("=== REPUBLICAÇÃO PROVISÓRIA DE VÍDEOS COM ÁUDIO ===")
    print("Publicações autorizadas:", ", ".join(
        f"#{x['id']} ({x['channel']})" for x in BATCH
    ))

    # Valida todo o lote antes de enviar qualquer vídeo.
    prepared = prepare_batch()
    print("\nPré-verificação concluída:")
    for item in prepared:
        print(
            f"  #{item['id']} | {item['channel']} | "
            f"Produto {item['product_id']} | Áudio OK"
        )

    # Bloqueia reexecução acidental, inclusive após interrupção.
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(
                f"Lote iniciado em {datetime.now().isoformat()}\n"
                "Não executar novamente sem conferir as plataformas.\n"
            )
    except FileExistsError:
        raise RuntimeError(
            f"Bloqueio já existe: {LOCK}\n"
            "O lote já foi iniciado anteriormente. Confira as plataformas "
            "e o relatório antes de qualquer nova tentativa."
        )

    report = {
        "started_at": datetime.now().isoformat(),
        "results": [],
        "note": "Lote único autorizado pelo usuário.",
    }

    for item in prepared:
        pid = item["id"]
        print(f"\nPublicando #{pid} em {item['channel']}...")

        try:
            external_id = publish(item)
            result = {
                "id": pid,
                "channel": item["channel"],
                "result": "Publicado",
                "external_id": external_id,
            }
            print(f"  SUCESSO — ID externo: {external_id}")

        except Exception as exc:
            message = str(exc)
            # Preserva o status anterior e o ID externo em caso de falha.
            db.execute(
                "UPDATE publications SET error=? WHERE id=?",
                (message[:2000], pid),
            )
            result = {
                "id": pid,
                "channel": item["channel"],
                "result": "Falha",
                "error": message,
            }
            print(f"  FALHA — {message}")

        report["results"].append(result)

        REPORT.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    report["finished_at"] = datetime.now().isoformat()
    REPORT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n=== RESULTADO FINAL ===")
    for result in report["results"]:
        print(
            f"#{result['id']} | {result['channel']} | {result['result']}"
        )

    print(f"\nRelatório salvo em: {REPORT}")
    print(f"Bloqueio de reexecução: {LOCK}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\nLOTE NÃO EXECUTADO OU INTERROMPIDO: {exc}")
        sys.exit(1)
