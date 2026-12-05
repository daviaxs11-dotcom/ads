"""Relatório de status de todas as APIs/serviços, para responder no WhatsApp.

Só faz consultas de leitura (nada é publicado, nenhum token é mostrado). Cada verificação roda
numa thread, com prazo total, para a resposta chegar rápido mesmo se uma API estiver lenta.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path

import requests

from modules.db import BASE, query, secret, setting

logger = logging.getLogger("vitrine_api_status")
DEADLINE = 30  # segundos para todas as verificações
OK, BAD, OFF = "✅", "❌", "➖"


def _short(exc, size=110):
    text = " ".join(str(exc).split())
    return text[:size] + ("…" if len(text) > size else "")


# ----------------------------------------------------------------------------
# Verificações individuais: devolvem (ícone, detalhe)
# ----------------------------------------------------------------------------
def check_waha():
    from modules import waha
    try:
        data = waha.session_status()
        state = waha._status_value(data)
        return (OK if str(state).upper() == "WORKING" else BAD), f"sessão {state}"
    except Exception as exc:
        return BAD, _short(exc)


def _meta_get(cfg, object_id, fields):
    version = (cfg.get("graph_version") or "v27.0").strip("/")
    response = requests.get(f"https://graph.facebook.com/{version}/{object_id}",
                            params={"fields": fields, "access_token": cfg["meta_access_token"]}, timeout=20)
    data = response.json()
    if not response.ok or data.get("error"):
        raise RuntimeError((data.get("error") or {}).get("message") or f"HTTP {response.status_code}")
    return data


def check_facebook(dest):
    try:
        data = _meta_get(dest.cfg, dest.cfg["meta_page_id"], "id,name")
        return OK, f"Página «{data.get('name') or dest.account}»"
    except Exception as exc:
        return BAD, _short(exc)


def check_instagram(dest):
    try:
        data = _meta_get(dest.cfg, dest.cfg["instagram_user_id"], "id,username")
        return OK, f"@{data.get('username') or dest.account}"
    except Exception as exc:
        return BAD, _short(exc)


def check_youtube(dest):
    try:
        from googleapiclient.discovery import build
        from modules import youtube
        with youtube.use_slot(dest.slot):
            credentials = youtube._credentials()
            service = build("youtube", "v3", credentials=credentials, cache_discovery=False)
            items = service.channels().list(part="snippet", mine=True).execute().get("items", [])
        if not items:
            return BAD, "autorizado, mas sem canal retornado"
        return OK, f"canal «{items[0]['snippet']['title']}»"
    except ImportError:
        return BAD, "bibliotecas do Google não instaladas"
    except Exception as exc:
        return BAD, _short(exc)


def check_ollama():
    from modules import llm
    try:
        models, url = llm.ollama_models(timeout=5)
    except Exception as exc:
        return BAD, _short(exc)
    wanted = llm.ollama_model()
    if llm._resolve_model(wanted, models):
        return OK, f"{url} · modelo {wanted}"
    return BAD, f"conectado, mas o modelo {wanted} não está instalado (ollama pull {wanted})"


def check_gemini():
    key = secret("GEMINI_API_KEY") or setting("gemini_api_key", "")
    if not key:
        return OFF, "chave não configurada"
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                         params={"key": key, "pageSize": 1}, timeout=20)
        return (OK, "chave válida") if r.ok else (BAD, f"HTTP {r.status_code}")
    except Exception as exc:
        return BAD, _short(exc)


def check_openrouter():
    key = secret("OPENROUTER_API_KEY") or setting("openrouter_api_key", "")
    if not key:
        return OFF, "chave não configurada"
    try:
        r = requests.get("https://openrouter.ai/api/v1/key",
                         headers={"Authorization": f"Bearer {key}"}, timeout=20)
        return (OK, "chave válida") if r.ok else (BAD, f"HTTP {r.status_code}")
    except Exception as exc:
        return BAD, _short(exc)


def check_public_url():
    base = (setting("meta_public_base_url") or "").strip().rstrip("/")
    if not base.startswith("https://"):
        return BAD, "URL pública HTTPS não configurada (Instagram não consegue buscar mídia)"
    folder = BASE / "static" / "fashion_ads"
    sample = next((p for p in sorted(folder.glob("*")) if p.is_file() and p.suffix.lower() in
                   (".jpg", ".jpeg", ".png", ".webp", ".mp4")), None) if folder.is_dir() else None
    url = f"{base}/static/fashion_ads/{sample.name}" if sample else base + "/"
    try:
        r = requests.head(url, timeout=15, allow_redirects=True)
        if r.status_code == 200:
            return OK, "túnel/servidor de imagens respondendo"
        return BAD, f"HTTP {r.status_code}: reinicie o túnel (./controle_portas.sh iniciar-tunel)"
    except Exception as exc:
        return BAD, f"sem resposta ({exc.__class__.__name__}): reinicie o túnel (./controle_portas.sh iniciar-tunel)"


def _alive(name):
    pid_file = BASE / ".run" / f"{name}.pid"
    try:
        pid = int(pid_file.read_text().strip())
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "ignore")
        return any(x in cmd for x in ("python", "streamlit", "cloudflared"))
    except (OSError, ValueError):
        return False


def check_services():
    names = {"scheduler": "agendador", "video_worker": "worker de vídeo", "webhook": "webhook WhatsApp",
             "streamlit": "painel", "public_images": "imagens públicas", "cloudflared": "túnel Cloudflare"}
    return {label: _alive(key) for key, label in names.items()}


# ----------------------------------------------------------------------------
# Relatório
# ----------------------------------------------------------------------------
def _active_pauses():
    now = datetime.now()
    out = []
    for row in query("SELECT key,value FROM settings WHERE key LIKE '%blocked_until' AND value<>''"):
        try:
            until = datetime.fromisoformat(row["value"])
        except ValueError:
            continue
        if until > now:
            name = row["key"].replace("dest_", "").replace("_blocked_until", "")
            out.append(f"{name} até {until.strftime('%d/%m %H:%M')}")
    return out


def _queue_summary():
    rows = {r["status"]: r["n"] for r in query("SELECT status, COUNT(*) n FROM publications GROUP BY status")}
    parts = [f"{rows[s]} {s.lower()}" for s in ("Aprovado", "Publicando", "Aguardando aprovação", "Falha") if rows.get(s)]
    errors = query("SELECT channel,error FROM publications WHERE status='Falha' AND COALESCE(error,'')<>'' "
                   "ORDER BY id DESC LIMIT 3")
    return parts, errors


def collect():
    """Roda todas as verificações em paralelo. Devolve dict de seções -> lista de (ícone, rótulo, detalhe)."""
    from modules import multi_publish
    jobs = []  # (seção, rótulo, função, args)
    jobs.append(("WhatsApp (WAHA)", "Sessão", check_waha, ()))
    for d in multi_publish.destinations("facebook"):
        jobs.append(("Facebook", d.label, check_facebook, (d,)))
    for d in multi_publish.destinations("instagram"):
        jobs.append(("Instagram", d.label, check_instagram, (d,)))
    for d in multi_publish.destinations("youtube"):
        jobs.append(("YouTube", d.label, check_youtube, (d,)))
    jobs.append(("IA", "Llama local (Ollama)", check_ollama, ()))
    jobs.append(("IA", "Gemini", check_gemini, ()))
    jobs.append(("IA", "OpenRouter", check_openrouter, ()))
    jobs.append(("Publicação", "URL pública (Instagram)", check_public_url, ()))

    pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix="status")
    futures = [(section, label, pool.submit(func, *args)) for section, label, func, args in jobs]
    wait([f for _, _, f in futures], timeout=DEADLINE)
    pool.shutdown(wait=False, cancel_futures=True)

    sections: dict = {}
    for section, label, future in futures:
        if future.done():
            try:
                icon, detail = future.result()
            except Exception as exc:
                icon, detail = BAD, _short(exc)
        else:
            icon, detail = BAD, f"sem resposta em {DEADLINE}s"
        sections.setdefault(section, []).append((icon, label, detail))
    for section in ("Facebook", "Instagram", "YouTube"):
        sections.setdefault(section, [(OFF, "nenhum destino configurado", "")])
    return sections


def report(webhook_alive=False):
    sections = collect()
    lines = [f"🩺 *Status das APIs* — {datetime.now().strftime('%d/%m %H:%M')}"]
    total_ok = total_bad = 0
    for section, items in sections.items():
        lines.append(f"\n*{section}*")
        for icon, label, detail in items:
            total_ok += icon == OK
            total_bad += icon == BAD
            lines.append(f"{icon} {label}" + (f" — {detail}" if detail else ""))
    lines.append(f"\n{OFF} TikTok — sem API (publicação assistida)")

    services = check_services()
    if webhook_alive:  # quem chama é o próprio webhook, então ele está no ar
        services['webhook WhatsApp'] = True
    lines.append("\n*Serviços*")
    for label, alive in services.items():
        lines.append(f"{OK if alive else BAD} {label}" + ("" if alive else " — parado"))
        total_ok += alive
        total_bad += not alive

    pauses = _active_pauses()
    if pauses:
        lines.append("\n*Pausas ativas*")
        lines += [f"⏸️ {p}" for p in pauses]

    parts, errors = _queue_summary()
    lines.append("\n*Fila de publicação*")
    lines.append(", ".join(parts) if parts else "nada pendente")
    for row in errors:
        lines.append(f"⚠️ {row['channel']}: {_short(row['error'], 90)}")

    lines.append(f"\n*Resumo:* {total_ok} ✅ · {total_bad} ❌")
    return "\n".join(lines)
