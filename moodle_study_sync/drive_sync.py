"""Espelho de materiais no Drive usando rclone, sem excluir arquivos remotos."""

from collections import defaultdict
import configparser
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import unicodedata
from urllib.parse import urlsplit

import requests

from .planner import ALLOWED_EXTENSIONS, _filesystem_path
from .storage import atomic_json, private_home

REMOTE = "study-drive:"


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def read_settings(root):
    path = Path(root) / "private/drive-settings.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"enabled": False}


def group_key(course):
    return course["semester"] + ":" + course["notebook_id"]


def component(value, limit=110):
    text = unicodedata.normalize("NFC", str(value))
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", text)
    text = " ".join(text.split()).strip(" .")[:limit].rstrip(" .")
    if not text or text in {".", ".."}:
        text = "Material"
    if re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", text):
        text = "_" + text
    return text


def pretty(value):
    return " ".join(word.lower() if i and word.lower() in {"de", "da", "do", "das", "dos", "e", "para"}
                    else word.capitalize() for i, word in enumerate(str(value).split()))


def digest(path):
    with _filesystem_path(Path(path)).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class DriveError(Exception):
    def __init__(self, stage):
        self.stage = stage
        super().__init__("A sincronização do Drive precisa de conferência.")


class Rclone:
    def __init__(self):
        self.home = private_home()
        self.config = self.home / "drive/rclone.conf"
        self.executable = self.home / "bin/rclone.exe"
        if not self.executable.is_file():
            located = shutil.which("rclone")
            if not located:
                raise DriveError("installation")
            self.executable = Path(located)
        if not self.config.is_file():
            raise DriveError("connection")

    def run(self, args, *, folder_id=None, timeout=1800):
        command = [str(self.executable), *map(str, args), "--config", str(self.config),
                   "--log-level", "ERROR", "--stats", "0", "--retries", "2",
                   "--low-level-retries", "5", "--contimeout", "30s", "--timeout", "3m"]
        if folder_id:
            if not re.fullmatch(r"[\w-]+", folder_id):
                raise DriveError("folder_identity")
            command += ["--drive-root-folder-id", folder_id]
        environment = {k: v for k, v in os.environ.items() if not k.startswith("RCLONE_")}
        try:
            result = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL,
                timeout=timeout, env=environment,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except (OSError, subprocess.SubprocessError):
            raise DriveError(str(args[0])) from None
        if result.returncode:
            log = self.home / "drive/last-error.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_bytes(result.stderr)
            raise DriveError(str(args[0]))
        return result.stdout.decode("utf-8-sig")

    def folders(self, parent=None):
        return json.loads(self.run(["lsjson", REMOTE, "--dirs-only", "--max-depth", "1"], folder_id=parent))

    def folder_url(self, folder_id):
        """Lê o link oficial usando a autorização já renovada pelo rclone."""
        if not re.fullmatch(r"[A-Za-z0-9_-]+", folder_id):
            raise DriveError("folder_identity")
        config = configparser.RawConfigParser()
        config.read(self.config, encoding="utf-8")
        try:
            token = json.loads(config.get("study-drive", "token"))["access_token"]
            response = requests.get("https://www.googleapis.com/drive/v3/files/" + folder_id,
                params={"fields": "id,mimeType,webViewLink"},
                headers={"Authorization": "Bearer " + token}, timeout=30)
            response.raise_for_status()
            data = response.json()
            url = data["webViewLink"]
            parsed = urlsplit(url)
            if (data["id"] != folder_id or data["mimeType"] != "application/vnd.google-apps.folder"
                    or parsed.scheme != "https" or parsed.hostname != "drive.google.com"
                    or not parsed.path.endswith("/folders/" + folder_id)):
                raise ValueError("Link da pasta inválido.")
            return url
        except (configparser.Error, KeyError, ValueError, requests.RequestException):
            raise DriveError("folder_metadata") from None

    def ensure_folder(self, name, parent=None, *, expected_id=None):
        children = self.folders(parent)
        if expected_id:
            found = [x for x in children if x["ID"] == expected_id]
            if len(found) != 1:
                raise DriveError("folder_missing")
            return expected_id
        found = [x for x in children if x["Name"] == name]
        if len(found) > 1:
            raise DriveError("ambiguous_folder")
        if not found:
            self.run(["mkdir", REMOTE + name], folder_id=parent)
            found = [x for x in self.folders(parent) if x["Name"] == name]
        if len(found) != 1:
            raise DriveError("folder_creation")
        return found[0]["ID"]

    def copy_and_check(self, source, manifest, folder_id):
        common = ["--files-from-raw", str(manifest), "--checkers", "4"]
        self.run(["copy", str(source), REMOTE, "--checksum", "--transfers", "2", *common], folder_id=folder_id)
        # Compara os bytes usando os hashes do Drive; arquivos extras são preservados.
        self.run(["check", str(source), REMOTE, "--one-way", *common], folder_id=folder_id)


def prepare_group(root, courses, record):
    """Seleciona somente arquivos ativos dos inventários, incluindo laboratórios."""
    root = Path(root).resolve()
    library = (root / "data/materials").resolve()
    key = group_key(courses[0])
    stage = root / "private/drive-staging" / hashlib.sha256(key.encode()).hexdigest()[:16]
    stage.mkdir(parents=True, exist_ok=True)
    entries = record.setdefault("entries", {})
    extensions = record.setdefault("extensions", {})
    used = {value.casefold() for value in entries.values()}
    planned, issues = {}, []
    identifiers = set()
    laboratories = 0
    for course in courses:
        inventory_path = (root / course["inventory"]).resolve()
        if not inventory_path.is_relative_to(root):
            raise DriveError("inventory_path")
        inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
        if str(inventory["course_id"]) != str(course["course_id"]) or inventory["google_notebook_id"] != course["notebook_id"]:
            raise DriveError("inventory_identity")
        for item in inventory["resources"]:
            if item.get("moodle_removed"):
                continue
            source = (root / item.get("local_path", "")).resolve()
            if not source.is_relative_to(library):
                issues.append({"title": item["title"], "action": "invalid_material_path"})
                continue
            if not _filesystem_path(source).is_file():
                issues.append({"title": item["title"], "action": "missing_file"})
                continue
            checksum = digest(source)
            if checksum != item.get("sha256"):
                issues.append({"title": item["title"], "action": "local_changed_after_collection"})
                continue
            identifier = json.dumps([str(course["course_id"]), str(item["resource_id"]), item.get("moodle_file_key", "")])
            if identifier in identifiers:
                raise DriveError("duplicate_resource")
            identifiers.add(identifier)
            relative = entries.get(identifier)
            # Python 3.14 considera o ponto final isolado uma extensão. O
            # rclone no Windows codifica esse ponto de outro modo; o nome de
            # envio deve terminar em um caractere normal, sem alterar bytes.
            extension = source.suffix if source.suffix != "." else ""
            previous_extension = extensions.get(identifier)
            changed_extension = (previous_extension is not None
                and previous_extension.casefold() != extension.casefold())
            mismatched_extension = (previous_extension is None and extension
                and relative and Path(relative).suffix.casefold() != extension.casefold())
            if not relative or relative.endswith((".", " ")) or changed_extension or mismatched_extension:
                folder = Path(component(course.get("room", "Teoria"))) / component(item.get("section") or "Geral", 75)
                base = component(item["title"], 105)
                relative = (folder / (base + extension)).as_posix()
                number = 2
                while relative.casefold() in used:
                    relative = (folder / (base + f" ({number})" + extension)).as_posix()
                    number += 1
                entries[identifier] = relative
                used.add(relative.casefold())
            extensions[identifier] = extension
            target = (stage / relative).resolve()
            if not target.is_relative_to(stage) or "\n" in relative or "\r" in relative:
                raise DriveError("staging_path")
            target_access = _filesystem_path(target)
            target_access.parent.mkdir(parents=True, exist_ok=True)
            if not target_access.exists() or digest(target) != checksum:
                temporary = _filesystem_path(target.with_name(target.name + ".tmp"))
                shutil.copyfile(_filesystem_path(source), temporary)
                if digest(temporary) != checksum:
                    raise DriveError("staging_changed")
                temporary.replace(target_access)
            planned[relative] = {"sha256": checksum, "size": _filesystem_path(source).stat().st_size}
            laboratories += source.suffix.lower() not in ALLOWED_EXTENSIONS
    manifest = stage.parent / (stage.name + "-files.txt")
    manifest.write_text("".join(name + "\n" for name in sorted(planned)), encoding="utf-8")
    return stage, manifest, {"files": len(planned), "laboratory_files": laboratories,
        "bytes": sum(x["size"] for x in planned.values()), "issues": issues}


def sync_drive(root, courses, *, progress=None, client=None):
    root = Path(root).resolve()
    settings = read_settings(root)
    if not settings.get("enabled"):
        return {"status": "disabled", "groups": []}
    report = {"started_at_utc": timestamp(), "status": "running", "groups": []}
    settings_path = root / "private/drive-settings.json"
    try:
        client = client or Rclone()
        root_id = client.ensure_folder("Meus Estudos", expected_id=settings.get("root_folder_id"))
        settings["root_folder_id"] = root_id
        if hasattr(client, "folder_url"):
            try:
                settings["url"] = client.folder_url(root_id)
            except DriveError:
                report["link_status"] = "pending"
        atomic_json(settings_path, settings)
        grouped = defaultdict(list)
        for course in courses:
            if not course.get("enabled", True):
                continue
            grouped[group_key(course)].append(course)
        for index, (key, rooms) in enumerate(grouped.items()):
            course = rooms[0]
            row = {"key": key, "name": course["name"], "semester": course["semester"],
                   "notebook_id": course["notebook_id"], "status": "running"}
            if progress:
                progress(phase="drive", course=course["name"], completed_courses=index,
                         total_courses=len(grouped), message="Atualizando a pasta no Google Drive")
            try:
                # OneDrive e antivírus podem manter um arquivo local aberto
                # brevemente. Repetir é seguro: IDs e nomes já são persistidos,
                # e a cópia remota compara conteúdo antes de enviar novamente.
                for attempt in range(4):
                    try:
                        semester = settings.setdefault("semesters", {}).setdefault(course["semester"], {})
                        semester["id"] = client.ensure_folder(pretty(course["semester"]), root_id, expected_id=semester.get("id"))
                        record = settings.setdefault("groups", {}).setdefault(key, {})
                        folder_name = record.get("name", pretty(course["name"]))
                        if not record.get("id"):
                            occupied = {r.get("name") for k, r in settings["groups"].items() if k != key and k.startswith(course["semester"] + ":")}
                            number = 2
                            while folder_name in occupied:
                                folder_name = pretty(course["name"]) + f" ({number})"
                                number += 1
                        record["id"] = client.ensure_folder(folder_name, semester["id"], expected_id=record.get("id"))
                        record["name"] = folder_name
                        if hasattr(client, "folder_url"):
                            try:
                                record["url"] = client.folder_url(record["id"])
                            except DriveError:
                                row["link_status"] = "pending"
                        atomic_json(settings_path, settings)
                        stage, manifest, info = prepare_group(root, rooms, record)
                        atomic_json(settings_path, settings)
                        if info["files"]:
                            client.copy_and_check(stage, manifest, record["id"])
                        row.update(info, folder_id=record["id"], url=record.get("url"),
                                   status="attention_required" if info["issues"] else "ok")
                    except PermissionError:
                        if attempt == 3:
                            raise
                        time.sleep(0.5 * 2**attempt)
                    else:
                        break
            except Exception as error:
                row.update(status="attention_required", error_type=type(error).__name__,
                           error_stage=getattr(error, "stage", "local_access" if isinstance(error, PermissionError) else "preparing"))
            report["groups"].append(row)
            atomic_json(root / "private/last-drive.json", report)
        report["status"] = "ok" if all(r["status"] == "ok" for r in report["groups"]) else "attention_required"
    except Exception as error:
        report.update(status="attention_required", error_type=type(error).__name__,
                      error_stage=getattr(error, "stage", "starting"))
    report.update(finished_at_utc=timestamp(), files_verified=sum(r.get("files", 0) for r in report["groups"] if r["status"] == "ok"),
                  laboratory_files=sum(r.get("laboratory_files", 0) for r in report["groups"] if r["status"] == "ok"))
    atomic_json(root / "private/last-drive.json", report)
    return report
