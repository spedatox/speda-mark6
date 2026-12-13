# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""An Office (OOXML) ZIP package that writes back only what was edited.

Every entry keeps its name, order, timestamp and compression method. An entry
whose XML was never marked changed is written from its original bytes, so the
uncompressed content of every untouched part is byte-identical to the source.
"""

import io
import zipfile

from lxml import etree

# A DOCX upload is at most a few MiB; these bounds only stop a hostile archive.
MAX_ENTRIES = 2000
MAX_UNCOMPRESSED = 256 * 1024 * 1024


class PackageError(ValueError):
    """The bytes are not a readable Office package."""


def xml_parser() -> etree.XMLParser:
    # No entity expansion, no network: an uploaded file is untrusted input.
    return etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False,
                           remove_blank_text=False, remove_comments=False)


class OoxmlPackage:
    def __init__(self, blob: bytes):
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                infos = archive.infolist()
                if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_UNCOMPRESSED:
                    raise PackageError("The file is too large to open safely.")
                self.infos = infos
                self.parts = {info.filename: archive.read(info) for info in infos}
        except (zipfile.BadZipFile, KeyError, OSError) as exc:
            raise PackageError("The file is not a readable Office document.") from exc
        if "[Content_Types].xml" not in self.parts:
            raise PackageError("The file is not a readable Office document.")
        self._roots: dict[str, etree._Element] = {}
        self.changed: set[str] = set()

    def names(self) -> list[str]:
        return [info.filename for info in self.infos]

    def root(self, name: str) -> etree._Element:
        if name not in self._roots:
            try:
                self._roots[name] = etree.fromstring(self.parts[name], xml_parser())
            except etree.XMLSyntaxError as exc:
                raise PackageError(f"Part {name} is not well-formed XML.") from exc
        return self._roots[name]

    def mark_changed(self, name: str) -> None:
        self.changed.add(name)

    def serialize(self, name: str) -> bytes:
        return etree.tostring(self._roots[name], xml_declaration=True, encoding="UTF-8", standalone=True)

    def save(self) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            for info in self.infos:
                data = self.serialize(info.filename) if info.filename in self.changed else self.parts[info.filename]
                entry = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                entry.compress_type = info.compress_type
                entry.external_attr = info.external_attr
                entry.create_system = info.create_system
                archive.writestr(entry, data)
        return out.getvalue()


def read_parts(blob: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        return {info.filename: archive.read(info) for info in archive.infolist()}
