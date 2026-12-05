#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="${1:-$HOME/Área de trabalho/fashion_ads_manager}"
DEST="${2:-$(dirname "$ROOT")/fashion_ads_manager_essencial.zip}"

if [[ ! -d "$ROOT" ]]; then
  echo "ERRO: pasta do projeto não encontrada: $ROOT" >&2
  echo "Uso: $0 [pasta_do_projeto] [arquivo_zip_saida]" >&2
  exit 1
fi

command -v python3 >/dev/null 2>&1 || {
  echo "ERRO: python3 não foi encontrado." >&2
  exit 1
}

mkdir -p "$(dirname "$DEST")"

python3 - "$ROOT" "$DEST" <<'PY'
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo
from datetime import datetime
import os
import sys

root = Path(sys.argv[1]).expanduser().resolve()
dest = Path(sys.argv[2]).expanduser().resolve()
project_name = "fashion_ads_manager"

if not root.is_dir():
    raise SystemExit(f"Pasta do projeto não encontrada: {root}")

# Pastas de código, interface, modelos e recursos necessários ao funcionamento.
source_dirs = {
    "modules", "pages", "scripts", "resources", "catalog_site",
    "static", "templates", "assets", "tests", "fonts", "music",
    "audio", "public", "src", "data",
}

# Arquivos de entrada e configuração que podem ficar na raiz.
root_files = {
    "app.py", "requirements.txt", "README.md", "README", ".gitignore",
    "pyproject.toml", "setup.cfg", "setup.py", "Pipfile", "Pipfile.lock",
    "docker-compose.yml", "docker-compose.yaml", "docker-compose.waha.yml",
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "wrangler.toml", "wrangler.json", "wrangler.jsonc",
}

root_prefixes = (
    "run_", "iniciar_", "parar_", "controle_",
)
root_suffixes = (".example", ".sample", ".template")

# Arquivos de mídia que fazem parte da biblioteca musical local.
audio_exts = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}

# Pastas sempre descartadas, inclusive em repositórios de templates.
excluded_dirs = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", "ENV",
    "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".cache", ".next", ".nuxt", "dist", "build",
    "out", ".run", "logs", "log", "backups", "backup",
    ".idea", ".fleet", "coverage", "htmlcov",
}

excluded_suffixes = {
    ".pyc", ".pyo", ".pyd", ".db", ".sqlite", ".sqlite3",
    ".log", ".tmp", ".swp", ".swo", ".bak", ".old", ".orig",
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".mpeg", ".mpg",
}

secret_names = {
    "secrets.toml", "youtube_token.json", "credentials.json",
    "token.json", "oauth_token.json", "id_rsa", "id_ed25519",
}

excluded_name_parts = (
    ".backup_", ".backup.", ".bak.", ".old.", ".orig.",
)


def is_example_file(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(root_suffixes) or lower.endswith(".example.toml")


def is_secret_or_backup(path: Path) -> bool:
    name = path.name.lower()
    if name in secret_names:
        return True
    if name.startswith(".env") and not is_example_file(name):
        return True
    if name in {".env", "secrets.toml"}:
        return True
    if any(part in name for part in excluded_name_parts):
        return True
    if ("token" in name or "credential" in name or "secret" in name) and not is_example_file(name):
        return True
    if path.suffix.lower() in {".pem", ".key", ".p12", ".pfx"}:
        return True
    return False


def is_excluded_path(rel: Path) -> bool:
    parts = rel.parts
    if any(part in excluded_dirs for part in parts):
        return True
    if any(part.startswith(".") and part != ".streamlit" for part in parts[:-1]):
        return True
    if is_secret_or_backup(rel):
        return True
    if rel.suffix.lower() in excluded_suffixes:
        return True

    # A pasta pública de imagens pode conter fotos temporárias de anúncios.
    # Mantém somente o marcador da pasta, sem copiar mídia de produtos.
    if len(parts) >= 2 and parts[0] == "static" and parts[1] == "fashion_ads":
        return rel.name != ".gitkeep"

    # O banco, imagens de produtos, MP4 gerados e demais dados operacionais
    # não são código-fonte e não devem ir no pacote essencial.
    if parts and parts[0] == "data":
        if len(parts) >= 2 and parts[1] in {"music", "audio"}:
            return rel.suffix.lower() not in audio_exts and rel.name not in {".gitkeep", "README.md"}
        return True

    # Configuração Streamlit: somente configuração geral e modelos de exemplo.
    if parts and parts[0] == ".streamlit":
        if len(parts) == 1:
            return True
        if rel.as_posix() not in {
            ".streamlit/config.toml",
            ".streamlit/secrets.toml.example",
            ".streamlit/secrets.toml.sample",
            ".streamlit/secrets.toml.template",
        }:
            return True

    # Arquivos de mídia gerados não entram; a biblioteca de áudio licenciada fica.
    if rel.suffix.lower() in audio_exts:
        allowed_audio_roots = {"resources", "music", "audio", "assets", "data"}
        if not any(part in allowed_audio_roots for part in parts[:-1]):
            return True

    # Impede incluir outros vídeos mesmo com extensão não listada acima.
    if rel.suffix.lower() in {".m4v", ".3gp", ".ts"}:
        return True

    return False


def is_selected(rel: Path) -> bool:
    if not rel.parts:
        return False
    top = rel.parts[0]

    if top in source_dirs:
        return True

    if top == ".streamlit":
        return True

    if len(rel.parts) == 1:
        name = rel.name
        if name in root_files:
            return True
        if name.startswith(root_prefixes) and name.endswith((".py", ".sh")):
            return True
        if name.startswith(".env") and is_example_file(name):
            return True
        if name.endswith(root_suffixes):
            return True

    return False


files = []
for path in root.rglob("*"):
    if not path.is_file():
        continue
    rel = path.relative_to(root)
    if not is_selected(rel) or is_excluded_path(rel):
        continue
    files.append((path, rel))

if not files:
    raise SystemExit("Nenhum arquivo essencial foi encontrado. Verifique a pasta do projeto.")

# Cria um manifesto para explicar o conteúdo e os itens deliberadamente excluídos.
manifest = f'''PACOTE ESSENCIAL — FASHION ADS MANAGER
Gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}
Origem: {root}

Incluído:
- Código principal, módulos e páginas Streamlit.
- Scripts de execução e utilitários do projeto.
- Recursos e templates, incluindo arquivos-fonte do Remotion quando presentes.
- Código-fonte do catálogo KedaStore.
- Configuração geral do Streamlit e modelos de configuração de exemplo.
- Biblioteca musical local em pastas music/audio/data/music, quando presente.
- Dependências Python e arquivos de instalação/documentação.

Excluído:
- .env real, secrets.toml real, tokens, credenciais e chaves privadas.
- Banco SQLite e dados pessoais/operacionais.
- .venv, node_modules, caches, .git, logs e backups.
- Fotos de produtos e arquivos gerados em data/images.
- Vídeos MP4 e outros vídeos gerados.

Observação: após extrair, instale as dependências de requirements.txt e configure
as credenciais a partir dos arquivos .example incluídos. O banco de dados e as
pastas operacionais são recriados pelo próprio aplicativo quando necessário.
'''

# ZIP recriado do zero, sem gravar dentro da pasta do projeto.
if dest == root or root in dest.parents:
    raise SystemExit("O ZIP de saída deve ficar fora da pasta do projeto.")

dest.parent.mkdir(parents=True, exist_ok=True)
count = 0
size = 0
with ZipFile(dest, "w", compression=ZIP_DEFLATED, compresslevel=7) as zf:
    for path, rel in sorted(files, key=lambda item: item[1].as_posix().lower()):
        arcname = f"{project_name}/{rel.as_posix()}"
        info = ZipInfo.from_file(path, arcname=arcname)
        info.compress_type = ZIP_DEFLATED
        with path.open("rb") as stream:
            data = stream.read()
        zf.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=7)
        count += 1
        size += len(data)

    zf.writestr(
        f"{project_name}/PACOTE_ESSENCIAL.txt",
        manifest,
        compress_type=ZIP_DEFLATED,
        compresslevel=7,
    )

with ZipFile(dest, "r") as zf:
    bad = zf.testzip()
    if bad:
        dest.unlink(missing_ok=True)
        raise SystemExit(f"Falha na validação do ZIP: {bad}")

print("ZIP criado e validado com sucesso.")
print(f"Arquivo: {dest}")
print(f"Arquivos incluídos: {count + 1}")
print(f"Tamanho original incluído: {size:,} bytes")
print(f"Tamanho compactado: {dest.stat().st_size:,} bytes")
PY
