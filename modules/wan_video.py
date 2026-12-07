"""Vídeos animados com o Wan 2.x rodando localmente.

Dois modos (Configurações > Wan 2.x):
  * Linha de comando: executa o SEU comando do Wan (ex.: python generate.py ...) uma vez por foto.
  * ComfyUI: executa o SEU workflow (formato API) no ComfyUI.
Os clipes gerados são unidos em um MP4 vertical 1080x1920 com o painel de texto/preço dos
outros modelos de vídeo.
"""
import copy
import json
import logging
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from pathlib import Path

import requests

from modules import llm
from modules.images import split_images

logger = logging.getLogger(__name__)

DEFAULT_URL = "http://127.0.0.1:8188"
DATA_DIR = Path(__file__).resolve().parents[1] / "data"
VIDEO_DIR = DATA_DIR / "videos"
WORKFLOW_DIR = DATA_DIR / "wan"
VIDEO_EXTS = {".mp4": 0, ".webm": 0, ".mov": 0, ".mkv": 0, ".gif": 1}
TEXT_KEYS = ("text", "positive_prompt", "prompt")
PROMPT_TAG, IMAGE_TAG, SEED_TAG = "{{PROMPT}}", "{{IMAGE}}", "{{SEED}}"


class WanError(RuntimeError):
    """Erro com mensagem pronta para mostrar ao usuário."""


# ---------------------------------------------------------------- configuração
def _setting(key, default=""):
    try:
        from modules.db import setting
        return setting(key, default) or default
    except Exception:
        return default


def comfy_url():
    return str(_setting("wan_comfy_url", DEFAULT_URL)).strip().rstrip("/") or DEFAULT_URL


def workflow_path():
    value = str(_setting("wan_workflow_path", "")).strip()
    return Path(value).expanduser() if value else None


def clips_count():
    try:
        return max(1, min(6, int(_setting("wan_clips", "3"))))
    except (TypeError, ValueError):
        return 3


def timeout_seconds():
    try:
        return max(2, int(_setting("wan_timeout_min", "30"))) * 60
    except (TypeError, ValueError):
        return 1800


def is_wan_template(template_id):
    return str(template_id or "").startswith("wan")


def _session():
    s = requests.Session()
    s.trust_env = False  # ignora proxy do sistema: o ComfyUI é local
    return s


def _urls(url):
    urls = [url]
    if "localhost" in url:
        urls.append(url.replace("localhost", "127.0.0.1"))
    return urls


# ----------------------------------------------------------------- conexão
def check_connection(url=None):
    """Devolve (url_que_funcionou, info). Levanta WanError se o ComfyUI não responder."""
    url = (url or comfy_url()).rstrip("/")
    last = None
    for candidate in _urls(url):
        try:
            r = _session().get(candidate + "/system_stats", timeout=5)
            r.raise_for_status()
            return candidate, r.json()
        except (requests.RequestException, ValueError) as exc:
            last = exc
    raise WanError(
        f"Não foi possível conectar ao ComfyUI em {url} ({type(last).__name__}). "
        "Abra o ComfyUI (python main.py) e confira o endereço em Configurações > Wan."
    )


# ---------------------------------------------------------------- workflow
def load_workflow(path=None):
    path = Path(path) if path else workflow_path()
    if not path:
        raise WanError("Nenhum workflow do Wan configurado. Envie o arquivo em Configurações > Wan.")
    if not path.is_file():
        raise WanError(f"Arquivo do workflow não encontrado: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise WanError(f"O workflow não é um JSON válido ({exc}).")
    if isinstance(data, dict) and "nodes" in data and "links" in data:
        raise WanError(
            "Esse arquivo está no formato de edição do ComfyUI. Exporte o workflow em formato API: "
            "menu Workflow > Export (API) (ou 'Save (API Format)' nas versões antigas)."
        )
    nodes = {k: v for k, v in (data or {}).items() if isinstance(v, dict) and "class_type" in v}
    if not nodes:
        raise WanError("O workflow não tem nós válidos. Exporte em formato API a partir do ComfyUI.")
    return nodes


def _is_link(value):
    return isinstance(value, list) and len(value) == 2 and isinstance(value[1], int) \
        and isinstance(value[0], (str, int))


def _find_text_target(wf, node_id, seen):
    """Segue as ligações a partir do amostrador até o nó que guarda o texto positivo."""
    node_id = str(node_id)
    node = wf.get(node_id)
    if not node or node_id in seen:
        return None
    seen.add(node_id)
    inputs = node.get("inputs", {})
    cls = node.get("class_type", "")
    for key in TEXT_KEYS:
        if isinstance(inputs.get(key), str) and re.search(r"encode|text|prompt", cls, re.I):
            return node_id, key
    if "Primitive" in cls and isinstance(inputs.get("value"), str):
        return node_id, "value"
    preferred = ["positive", "conditioning", "conditioning_1", "text_embeds", *TEXT_KEYS]
    skip = {"negative", "negative_prompt", "conditioning_2"}
    keys = preferred + [k for k in inputs if k not in preferred and k not in skip]
    for key in keys:
        value = inputs.get(key)
        if _is_link(value):
            found = _find_text_target(wf, value[0], seen)
            if found:
                return found
    return None


def inspect_workflow(wf):
    """Resumo do que o módulo vai preencher (usado no teste das Configurações)."""
    placeholders = {tag: any(tag in json.dumps(n.get("inputs", {})) for n in wf.values())
                    for tag in (PROMPT_TAG, IMAGE_TAG)}
    load_nodes = [i for i, n in wf.items() if n.get("class_type") == "LoadImage"]
    targets = set()
    for nid, node in wf.items():
        inputs = node.get("inputs", {})
        if any(_is_link(inputs.get(k)) for k in ("positive", "text_embeds")) and \
                any(k in inputs for k in ("seed", "noise_seed", "steps", "cfg")):
            found = _find_text_target(wf, nid, set())
            if found:
                targets.add(found)
    saves = [i for i, n in wf.items()
             if re.search(r"save|combine|output|preview", n.get("class_type", ""), re.I)
             and re.search(r"video|animated|combine|gif|webp", n.get("class_type", ""), re.I)]
    return {
        "image_nodes": load_nodes, "text_targets": sorted(targets), "save_nodes": saves,
        "prompt_placeholder": placeholders[PROMPT_TAG], "image_placeholder": placeholders[IMAGE_TAG],
    }


def prepare_workflow(wf, image_name, prompt, seed):
    wf = copy.deepcopy(wf)
    used = set()
    for node in wf.values():
        inputs = node.get("inputs", {})
        for key, value in list(inputs.items()):
            if not isinstance(value, str):
                continue
            if value.strip() == SEED_TAG:
                inputs[key] = seed
                used.add("seed")
                continue
            if PROMPT_TAG in value:
                value = value.replace(PROMPT_TAG, prompt)
                used.add("prompt")
            if IMAGE_TAG in value:
                value = value.replace(IMAGE_TAG, image_name)
                used.add("image")
            inputs[key] = value

    if "image" not in used:
        for node in wf.values():
            if node.get("class_type") == "LoadImage":
                node["inputs"]["image"] = image_name
                used.add("image")

    if "prompt" not in used:
        targets = set()
        for nid, node in wf.items():
            inputs = node.get("inputs", {})
            if any(_is_link(inputs.get(k)) for k in ("positive", "text_embeds")) and \
                    any(k in inputs for k in ("seed", "noise_seed", "steps", "cfg")):
                found = _find_text_target(wf, nid, set())
                if found:
                    targets.add(found)
        for nid, key in targets:
            wf[nid]["inputs"][key] = prompt
            used.add("prompt")
    if "prompt" not in used:
        raise WanError(
            "Não encontrei no workflow o campo do texto (prompt positivo). "
            f"Escreva {PROMPT_TAG} nesse campo, salve o workflow em formato API e envie de novo."
        )

    if "seed" not in used:
        for node in wf.values():
            inputs = node.get("inputs", {})
            for key in ("seed", "noise_seed"):
                if isinstance(inputs.get(key), int) and not isinstance(inputs.get(key), bool):
                    inputs[key] = seed
    return wf, ("image" in used)


# ------------------------------------------------------------------ ComfyUI
def upload_image(url, image_path):
    path = Path(image_path)
    name = f"fashionads_{uuid.uuid4().hex[:10]}{path.suffix.lower() or '.png'}"
    try:
        with open(path, "rb") as fh:
            r = _session().post(url + "/upload/image", files={"image": (name, fh)},
                                data={"overwrite": "true", "type": "input"}, timeout=60)
        r.raise_for_status()
        return r.json().get("name") or name
    except (requests.RequestException, ValueError) as exc:
        raise WanError(f"Falha ao enviar a foto ao ComfyUI: {exc}")


def _node_errors_text(payload):
    parts = []
    err = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(err, dict):
        parts.append(str(err.get("message") or err.get("type") or ""))
        if err.get("details"):
            parts.append(str(err["details"]))
    for nid, info in (payload.get("node_errors") or {}).items():
        for e in info.get("errors", []):
            parts.append(f"nó {nid} ({info.get('class_type')}): {e.get('message')} {e.get('details', '')}".strip())
    return " | ".join(p for p in parts if p) or "motivo não informado"


def queue_prompt(url, wf):
    try:
        r = _session().post(url + "/prompt", json={"prompt": wf, "client_id": uuid.uuid4().hex}, timeout=60)
    except requests.RequestException as exc:
        raise WanError(f"Falha ao enviar o workflow ao ComfyUI: {exc}")
    if r.status_code != 200:
        try:
            detail = _node_errors_text(r.json())
        except ValueError:
            detail = r.text[:300]
        raise WanError(
            f"O ComfyUI recusou o workflow: {detail}. Verifique se os modelos do Wan e os nós "
            "personalizados estão instalados e se o workflow roda no próprio ComfyUI."
        )
    try:
        return r.json()["prompt_id"]
    except (ValueError, KeyError):
        raise WanError("Resposta inesperada do ComfyUI ao enfileirar o workflow.")


def wait_result(url, prompt_id, timeout, progress=None):
    started = time.time()
    while time.time() - started < timeout:
        try:
            r = _session().get(f"{url}/history/{prompt_id}", timeout=15)
            data = r.json() if r.ok else {}
        except (requests.RequestException, ValueError):
            data = {}
        entry = data.get(prompt_id)
        if entry:
            status = entry.get("status", {})
            if status.get("status_str") == "error":
                detail = ""
                for kind, info in status.get("messages", []):
                    if kind == "execution_error":
                        detail = f"{info.get('node_type', '')}: {info.get('exception_message', '')}".strip()
                raise WanError("O ComfyUI falhou ao gerar o vídeo: " + (detail or "erro de execução") +
                               " (muitas vezes é falta de memória da placa de vídeo: reduza resolução ou frames).")
            if status.get("completed") or entry.get("outputs"):
                return entry
        if progress:
            progress(f"Gerando no Wan… {int(time.time() - started)}s")
        time.sleep(3)
    try:
        _session().post(url + "/interrupt", timeout=5)
    except requests.RequestException:
        pass
    raise WanError(f"O Wan excedeu o tempo limite de {timeout // 60} minutos. "
                   "Aumente o limite em Configurações > Wan ou reduza frames/resolução no workflow.")


def pick_output(entry):
    candidates = []
    for out in (entry.get("outputs") or {}).values():
        for key in ("videos", "gifs", "images"):
            for item in out.get(key, []) if isinstance(out, dict) else []:
                ext = Path(str(item.get("filename", ""))).suffix.lower()
                if ext in VIDEO_EXTS and item.get("type") != "temp":
                    candidates.append((VIDEO_EXTS[ext], item))
    if not candidates:
        raise WanError(
            "O ComfyUI terminou, mas não salvou um arquivo de vídeo (MP4/WebM). Use no workflow um nó "
            "de salvar vídeo, como 'Save Video' ou 'Video Combine', em vez de salvar só imagens."
        )
    candidates.sort(key=lambda c: c[0])
    return candidates[0][1]


def download_output(url, item, destination):
    params = {"filename": item["filename"], "subfolder": item.get("subfolder", ""),
              "type": item.get("type", "output")}
    try:
        with _session().get(url + "/view", params=params, stream=True, timeout=120) as r:
            r.raise_for_status()
            with open(destination, "wb") as fh:
                for chunk in r.iter_content(1 << 20):
                    fh.write(chunk)
    except requests.RequestException as exc:
        raise WanError(f"Falha ao baixar o vídeo do ComfyUI: {exc}")
    return destination


def generate_clip(image_path, prompt, destination, wf=None, url=None, progress=None):
    url = url or check_connection()[0]
    wf = wf or load_workflow()
    image_name = upload_image(url, image_path)
    seed = random.randint(1, 2**31 - 1)
    prepared, uses_image = prepare_workflow(wf, image_name, prompt, seed)
    if not uses_image:
        logger.warning("O workflow do Wan não tem nó LoadImage: a foto do produto não será usada.")
    prompt_id = queue_prompt(url, prepared)
    entry = wait_result(url, prompt_id, timeout_seconds(), progress)
    return download_output(url, pick_output(entry), destination)


# ------------------------------------------------------ modo linha de comando
CLI_PLACEHOLDERS = ("IMAGE", "PROMPT", "OUTPUT", "SEED", "OUTPUT_DIR")
CLI_EXAMPLE = (
    "cd ~/Wan2.1 && source venv/bin/activate && python generate.py --task i2v-14B --size 832*480 "
    "--ckpt_dir ./Wan2.1-I2V-14B-480P --image {IMAGE} --prompt {PROMPT} --save_file {OUTPUT} "
    "--offload_model True --t5_cpu"
)
_NEW_VIDEO_EXTS = (".mp4", ".webm", ".mov", ".mkv")


def backend():
    value = str(_setting("wan_backend", "")).strip().lower()
    if value in ("cli", "comfyui"):
        return value
    return "cli" if cli_command() else "comfyui"


def cli_command():
    return str(_setting("wan_cli_command", "")).strip()


def _opt_path(key):
    value = str(_setting(key, "")).strip()
    return Path(value).expanduser() if value else None


def cli_cwd():
    return _opt_path("wan_cli_cwd")


def cli_output_dir():
    return _opt_path("wan_cli_output_dir")


def _quote(value):
    return shlex.quote(str(value)) if os.name != "nt" else subprocess.list2cmdline([str(value)])


def render_cli_command(template, values):
    """Troca {IMAGE}, {PROMPT}... por valores já protegidos (aspas/espaços/caracteres especiais)."""
    names = "|".join(CLI_PLACEHOLDERS)
    # se o usuário escreveu "{PROMPT}" com aspas, remove as dele: o sistema coloca as corretas
    template = re.sub(r"([\"'])\{(%s)\}\1" % names, r"{\2}", template)
    return re.sub(r"\{(%s)\}" % names, lambda m: _quote(values[m.group(1)]), template)


def check_cli_setup(template=None, cwd=None):
    """Valida a configuração sem executar o Wan. Devolve (comando_de_exemplo, avisos)."""
    template = (template if template is not None else cli_command()).strip()
    if not template:
        raise WanError("Nenhum comando do Wan configurado. Cole o comando que você usa em Configurações > Wan.")
    missing = [n for n in ("IMAGE", "PROMPT") if "{%s}" % n not in template]
    if missing:
        what = {"IMAGE": "{IMAGE} no lugar do caminho da foto", "PROMPT": "{PROMPT} no lugar do texto"}
        raise WanError("O comando precisa ter " + " e ".join(what[n] for n in missing) +
                       ". Exemplo: " + CLI_EXAMPLE)
    cwd = cwd if cwd is not None else cli_cwd()
    if cwd and not Path(cwd).is_dir():
        raise WanError(f"A pasta de execução não existe: {cwd}")
    warnings = []
    if "{OUTPUT}" not in template:
        warnings.append("Sem {OUTPUT} no comando: o sistema vai procurar o vídeo novo na pasta de execução "
                        "(ou na pasta de saída informada).")
    try:
        first = shlex.split(template.splitlines()[0])[0]
        if first not in ("cd", "source", ".", "conda", "bash", "sh", "export", "set") and "=" not in first:
            found = Path(first).expanduser().exists() if "/" in first else shutil.which(first)
            if not found:
                warnings.append(f'Não encontrei o programa "{first}". Use o caminho completo do Python do Wan '
                                "(ex.: /home/voce/Wan2.1/venv/bin/python).")
    except (ValueError, IndexError):
        pass
    sample = render_cli_command(template, {
        "IMAGE": "/caminho/foto.jpg", "PROMPT": "texto de exemplo", "OUTPUT": "/caminho/clipe.mp4",
        "SEED": 123, "OUTPUT_DIR": "/caminho"})
    return sample, warnings


def _find_new_video(folders, since):
    found = []
    for folder in folders:
        if folder and Path(folder).is_dir():
            for f in Path(folder).iterdir():
                if f.suffix.lower() in _NEW_VIDEO_EXTS and f.is_file() and f.stat().st_mtime >= since - 1 \
                        and f.stat().st_size > 0:
                    found.append(f)
    return max(found, key=lambda f: f.stat().st_mtime) if found else None


def _run_shell(command, cwd, timeout, progress=None):
    kwargs = dict(shell=True, cwd=str(cwd) if cwd else None, stdout=subprocess.PIPE,
                  stderr=subprocess.STDOUT, text=True, errors="replace", bufsize=1)
    if os.name != "nt":
        kwargs.update(executable="/bin/bash", start_new_session=True)
    proc = subprocess.Popen(command, **kwargs)
    tail = deque(maxlen=40)

    def reader():
        for line in proc.stdout:
            line = line.strip()
            if line:
                tail.append(line)
                if progress:
                    progress(line[-110:])

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            if os.name != "nt":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass
        raise WanError(f"O Wan excedeu o tempo limite de {timeout // 60} minutos e foi interrompido. "
                       "Aumente o limite em Configurações > Wan ou reduza resolução/frames no comando.")
    thread.join(timeout=5)
    return proc.returncode, "\n".join(tail)


def generate_clip_cli(image_path, prompt, destination, progress=None):
    template = cli_command()
    check_cli_setup(template)
    destination = Path(destination)
    values = {"IMAGE": str(Path(image_path).resolve()), "PROMPT": prompt, "OUTPUT": str(destination),
              "SEED": random.randint(1, 2**31 - 1), "OUTPUT_DIR": str(destination.parent)}
    command = render_cli_command(template, values)
    started = time.time()
    code, tail = _run_shell(command, cli_cwd(), timeout_seconds(), progress)
    if code != 0:
        low = tail.lower()
        hint = ""
        if "out of memory" in low or "oom" in low:
            hint = " Falta de memória da placa de vídeo: use --offload_model True --t5_cpu ou uma resolução menor."
        elif "not found" in low or "no such file" in low:
            hint = " Confira os caminhos do comando (programa, modelo, pasta de execução)."
        raise WanError(f"O comando do Wan terminou com erro (código {code}).{hint}\nÚltimas linhas:\n{tail[-1200:]}")
    if destination.is_file() and destination.stat().st_size > 0:
        return destination
    produced = _find_new_video([cli_output_dir(), cli_cwd(), Path.cwd(), destination.parent], started)
    if not produced:
        raise WanError(
            "O comando terminou, mas não encontrei o vídeo gerado. Use {OUTPUT} no comando "
            "(ex.: --save_file {OUTPUT}) ou informe a pasta onde o Wan salva os vídeos em Configurações."
        )
    shutil.copy2(produced, destination)
    return destination


# -------------------------------------------------------------------- vídeo
def build_prompt(product):
    title = (product.get("title") or "fashion product").strip()
    static = (f"Vertical fashion commercial video of: {title}. Smooth slow cinematic camera movement, "
              "gentle natural motion, soft studio lighting, fabric texture details, premium e-commerce look.")
    try:
        result = llm.generate_json(
            "Escreva em INGLÊS um prompt curto (máximo 60 palavras) para um modelo de vídeo animar a "
            "foto de um produto de moda em um comercial vertical. Descreva movimento suave de câmera, "
            "luz e o produto. Não invente detalhes, não peça texto na tela.\n"
            f"Produto: {title}\nCategoria: {product.get('category') or ''}\nCor: {product.get('color') or ''}\n"
            'Responda somente JSON: {"prompt": "..."}',
            temperature=0.4, timeout=60)
        text = str(result.get("prompt", "")).strip()
        if 20 <= len(text) <= 600:
            return text
    except Exception as exc:
        logger.info("Prompt do Wan: usando texto padrão (%s)", exc)
    return static


def _probe_duration(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=30)
        return float(out.stdout.strip())
    except (ValueError, OSError, subprocess.SubprocessError):
        return 0.0


def compose_video(clips, overlay_png, output):
    if not shutil.which("ffmpeg"):
        raise WanError("FFmpeg não está instalado.")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    for clip in clips:
        cmd += ["-i", str(clip)]
    cmd += ["-loop", "1", "-i", str(overlay_png)]
    filters = [
        f"[{i}:v]scale=1080:1920:force_original_aspect_ratio=decrease,"
        f"pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x11131a,setsar=1,fps=30,format=yuv420p[v{i}]"
        for i in range(len(clips))
    ]
    filters.append("".join(f"[v{i}]" for i in range(len(clips))) + f"concat=n={len(clips)}:v=1:a=0[base]")
    filters.append(f"[{len(clips)}:v]format=rgba[ov]")
    filters.append("[base][ov]overlay=0:0:shortest=1,format=yuv420p[out]")
    cmd += ["-filter_complex", ";".join(filters), "-map", "[out]", "-an", "-r", "30",
            "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(output)]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        raise WanError("A montagem final do vídeo excedeu 15 minutos.")
    if result.returncode != 0:
        raise WanError("Erro do FFmpeg ao montar o vídeo: " + (result.stderr or "")[-1500:])


def generate_wan_product_video(product, caption="", output=None, template_id="wan_i2v",
                               coupon=None, progress=None):
    """Gera o vídeo com Wan. Devolve (caminho_do_mp4, duração_em_segundos)."""
    from modules.video_generator import _make_overlay  # import tardio: evita ciclo

    photos = [Path(p) for p in split_images(product.get("images")) if Path(p).is_file()][:clips_count()]
    if not photos:
        raise WanError("O produto não possui fotos válidas para animar.")

    use_cli = backend() == "cli"
    if use_cli:
        check_cli_setup()
        url = wf = None
    else:
        url, _ = check_connection()
        wf = load_workflow()
    prompt = build_prompt(product)
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    output = Path(output) if output else VIDEO_DIR / f"video_wan_{uuid.uuid4().hex}.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="fashion_wan_") as temp:
        clips = []
        for index, photo in enumerate(photos, 1):
            if progress:
                progress(f"Wan: clipe {index} de {len(photos)}…")
            dest = Path(temp) / f"clip_{index}.mp4"
            step = (lambda m, i=index: progress and progress(f"Clipe {i}/{len(photos)}: {m}"))
            if use_cli:
                clips.append(generate_clip_cli(photo, prompt, dest, progress=step))
            else:
                clips.append(generate_clip(photo, prompt, dest, wf=wf, url=url, progress=step))
        overlay = Path(temp) / "overlay.png"
        _make_overlay(product, caption, overlay, "editorial", coupon=coupon)
        compose_video(clips, overlay, output)

    if not output.is_file() or output.stat().st_size == 0:
        raise WanError("O vídeo final não foi criado corretamente.")
    return output, _probe_duration(output)
