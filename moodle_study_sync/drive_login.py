"""Conexão OAuth oficial do Drive, guardada fora da biblioteca e do OneDrive."""

import argparse
import configparser
import json
import os
from pathlib import Path
import subprocess
import re
from urllib.parse import urlsplit

from .drive_sync import read_settings, Rclone
from .storage import atomic_json, private_home


def validate_client(document):
    client = document.get("installed") if isinstance(document, dict) else None
    if not isinstance(client, dict):
        raise ValueError("Escolha o JSON de um cliente OAuth do tipo Aplicativo para computador.")
    if (not isinstance(client.get("client_id"), str)
            or not re.fullmatch(r"[A-Za-z0-9_-]+\.apps\.googleusercontent\.com", client["client_id"])
            or not isinstance(client.get("client_secret"), str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", client["client_secret"])):
        raise ValueError("O arquivo não contém uma configuração válida do Google.")
    if client.get("auth_uri") not in {"https://accounts.google.com/o/oauth2/auth", "https://accounts.google.com/o/oauth2/v2/auth"} or client.get("token_uri") != "https://oauth2.googleapis.com/token":
        raise ValueError("A configuração precisa usar os servidores oficiais do Google.")
    redirects = client.get("redirect_uris", [])
    if not redirects or not isinstance(redirects, list):
        raise ValueError("O cliente precisa permitir a autorização local do computador.")
    for uri in redirects:
        if not isinstance(uri, str):
            raise ValueError("Endereço de retorno inválido.")
        parsed = urlsplit(uri)
        if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "[::1]", "::1"} or parsed.username or parsed.password:
            raise ValueError("O cliente precisa permitir somente retornos locais.")
    return client


def save_client(document, root=None):
    client = validate_client(document)
    path = private_home() / "drive/oauth-client.json"
    if root and path.exists() and read_settings(root).get("root_folder_id"):
        previous = validate_client(json.loads(path.read_text(encoding="utf-8")))
        if previous["client_id"] != client["client_id"]:
            raise ValueError("Este Drive já usa outro aplicativo. Confira a migração antes de trocar a configuração.")
    atomic_json(path, document)


def prepare_config(root):
    home = private_home()
    client_path = home / "drive/oauth-client.json"
    if not client_path.is_file():
        raise ValueError("Falta a configuração própria do Google. Selecione o JSON do aplicativo no cartão Google Drive.")
    client = validate_client(json.loads(client_path.read_text(encoding="utf-8")))
    config = home / "drive/rclone.conf"
    parsed = configparser.RawConfigParser()
    if config.exists():
        parsed.read(config, encoding="utf-8")
    section = "study-drive"
    if not parsed.has_section(section):
        parsed.add_section(section)
    previous_id = parsed.get(section, "client_id", fallback="")
    if previous_id != client["client_id"]:
        if read_settings(root).get("root_folder_id"):
            raise ValueError("Este Drive já usa outro aplicativo. Confira a migração antes de trocar a configuração.")
        parsed.remove_option(section, "token")
    for key, value in {"type": "drive", "scope": "drive.file", "client_id": client["client_id"],
                       "client_secret": client["client_secret"]}.items():
        parsed.set(section, key, value)
    config.parent.mkdir(parents=True, exist_ok=True)
    temporary = config.with_suffix(".conf.tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        parsed.write(stream)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(config)
    return config


def connect(root):
    home = private_home()
    executable = home / "bin/rclone.exe"
    if not executable.is_file():
        raise FileNotFoundError("Instale o rclone seguindo docs/DRIVE.md.")
    folder = home / "drive"
    folder.mkdir(parents=True, exist_ok=True)
    config = prepare_config(root)
    # rclone pode imprimir tokens ao concluir a configuração. Nunca encaminhar
    # essa saída ao console, ao painel nem aos relatórios da biblioteca.
    with (folder / "connection.log").open("wb") as log:
        result = subprocess.run([str(executable), "config", "reconnect", "study-drive:",
            "--config", str(config), "--auto-confirm"],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=1200,
            env={k: v for k, v in os.environ.items() if not k.startswith("RCLONE_")},
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if result.returncode:
        raise PermissionError("A conexão com o Drive não foi concluída.")
    Rclone().folders()
    settings = read_settings(root)
    settings["enabled"] = True
    atomic_json(Path(root) / "private/drive-settings.json", settings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-file", type=Path, help="JSON do cliente OAuth para computador baixado do Google Cloud")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    runtime = json.loads((root / "private/runtime.local.json").read_text(encoding="utf-8")) if (root / "private/runtime.local.json").exists() else {}
    if runtime.get("private_home"):
        os.environ["MOODLE_STUDY_SYNC_HOME"] = runtime["private_home"]
    if args.client_file:
        if args.client_file.stat().st_size > 32768:
            parser.error("Arquivo de configuração grande demais.")
        save_client(json.loads(args.client_file.read_text(encoding="utf-8-sig")), root)
    connect(root)
    print("Google Drive conectado.", flush=True)
