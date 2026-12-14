"""G32–G34: file metadata and content, trimmed to what the user can open, as SharePoint and OneDrive do."""

from __future__ import annotations

import base64
import hashlib
from urllib.parse import quote

from ..types import GraphError, Json
from . import office
from .base import Call, MockBase, iso, select
from .data import stable_uuid
from .state import DriveFile

MAX_CONVERT_BYTES = 2 * 1024 * 1024  # 04 G34: conversion to PDF takes source files up to 2 MB


def _not_found() -> GraphError:
    return GraphError(404, "itemNotFound", "The resource could not be found.")


class FilesMixin(MockBase):
    def can_read_file(self, key: str, file: DriveFile) -> bool:
        if file.site is not None:
            return self.democo.can_read_site(key, file.site)
        return file.owner == key  # OneDrive files aren't shared in DemoCo

    def find_file(self, call: Call) -> DriveFile:
        file = self.files.get(call.ids["item"])
        if file is None or file.drive_id != call.ids["drive"] or not self.can_read_file(call.me.key, file):
            raise _not_found()
        return file

    def file_bytes(self, file: DriveFile, fmt: str | None = None) -> bytes:
        target = fmt or file.fmt
        cache_key = f"{file.id}:{target}"
        if cache_key not in self._content:
            title = file.name.rsplit(".", 1)[0]
            author = self.person(file.created_by).name
            if target == file.fmt:
                data = office.build(
                    target, title=title, author=author, created=file.created, modified=file.modified,
                    text=file.text, rows=file.rows, slides=file.slides,
                )  # fmt: skip
            else:
                data = office.build(
                    "pdf", title=title, author=author, created=file.created, modified=file.modified,
                    text=file.plain_text(),
                )  # fmt: skip
            self._content[cache_key] = data
        return self._content[cache_key]

    def site_id(self, file: DriveFile) -> str:
        if file.site is not None:
            return f"democo.sharepoint.example,{stable_uuid('site', file.site)},{stable_uuid('web', file.site)}"
        owner = str(file.owner)
        return f"democo-my.sharepoint.example,{stable_uuid('site', 'my', owner)},{stable_uuid('web', 'my', owner)}"

    def file_root(self, file: DriveFile) -> str:
        if file.site is not None:
            return f"https://democo.sharepoint.example/sites/{file.site}"
        personal = self.person(str(file.owner)).email.replace(".", "_").replace("@", "_")
        return f"https://democo-my.sharepoint.example/personal/{personal}"

    def file_web_url(self, file: DriveFile) -> str:
        library = "Shared%20Documents" if file.site is not None else "Documents"
        return f"{self.file_root(file)}/{library}/{quote(file.folder)}/{quote(file.name)}"

    def file_unique_id(self, file: DriveFile) -> str:
        return stable_uuid("unique", file.id)

    def driveitem_json(self, file: DriveFile, call: Call | None = None) -> Json:
        data = self.file_bytes(file)
        unique = self.file_unique_id(file).upper()
        creator, modifier = self.person(file.created_by), self.person(file.modified_by)
        tempauth = "mock." + hashlib.sha256(f"tempauth/{file.id}".encode()).hexdigest()[:48]
        out: Json = {
            "@odata.context": self.context(f"drives('{file.drive_id}')/items/$entity"),
            "@microsoft.graph.downloadUrl": (
                f"{self.file_root(file)}/_layouts/15/download.aspx?UniqueId={unique.lower()}"
                f"&Translate=false&tempauth={tempauth}&ApiVersion=2.0"
            ),
            "createdDateTime": iso(file.created),
            "eTag": f'"{{{unique}}},1"',
            "id": file.id,
            "lastModifiedDateTime": iso(file.modified),
            "name": file.name,
            "webUrl": self.file_web_url(file),
            "cTag": f'"c:{{{unique}}},1"',
            "size": len(data),
            "createdBy": {"user": {"email": creator.email, "id": creator.id, "displayName": creator.name}},
            "lastModifiedBy": {"user": {"email": modifier.email, "id": modifier.id, "displayName": modifier.name}},
            "parentReference": {
                "driveType": "documentLibrary" if file.site is not None else "business",
                "driveId": file.drive_id,
                "id": file.folder_id,
                "name": file.folder,
                "path": f"/drives/{file.drive_id}/root:/{file.folder}",
                "siteId": self.site_id(file),
            },
            "file": {
                "mimeType": office.CONTENT_TYPES[file.fmt],
                "hashes": {"quickXorHash": base64.b64encode(hashlib.sha1(data).digest()).decode()},  # noqa: S324
            },
            "fileSystemInfo": {"createdDateTime": iso(file.created), "lastModifiedDateTime": iso(file.modified)},
        }
        return select(out, call.select if call else None)

    # G32
    def get_drive_item(self, call: Call) -> Json:
        return self.driveitem_json(self.find_file(call), call)

    # G33 and G34
    def download_content(self, call: Call) -> bytes:
        file = self.find_file(call)
        fmt = call.params.get("format")
        if fmt is None:
            return self.file_bytes(file)
        if fmt.lower() != "pdf":
            raise GraphError(400, "invalidRequest", "Mock: only format=pdf is used (04 G34).")
        if file.fmt == "pdf":
            raise GraphError(406, "notSupported", "Mock: the file is already a PDF. Download it without format.")
        if len(self.file_bytes(file)) > MAX_CONVERT_BYTES:
            raise GraphError(400, "invalidRequest", "Mock: conversion to PDF takes files up to 2 MB.")
        return self.file_bytes(file, "pdf")
