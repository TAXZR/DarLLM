import tempfile
import unittest
import zlib
from pathlib import Path

from app.core.file_manager import FileManager
from app.core.file_search import FileSearchEngine
from app.core.pdf_engine import PDFEngine


def build_test_pdf(path: Path, *, compressed: bool = False) -> None:
    objects = []

    def add(data: bytes):
        objects.append(data)
        return len(objects)

    add(b"<< /Type /Catalog /Pages 2 0 R >>")
    add(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    add(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>")
    add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    stream = b"BT /F1 12 Tf 72 720 Td (DarLLM PDF Test) Tj ET"
    filter_entry = b""
    if compressed:
        filter_entry = b" /Filter /FlateDecode"
        stream = zlib.compress(stream)
    add(b"<< /Length " + str(len(stream)).encode() + filter_entry + b" >>\nstream\n" + stream + b"\nendstream")

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]

    for index, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode())
        out.extend(obj)
        out.extend(b"\nendobj\n")

    xref = len(out)
    out.extend(f"xref\n0 {len(objects)+1}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())

    out.extend(
        f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )

    path.write_bytes(out)


class FilesPDFEngineTests(unittest.TestCase):
    def test_pdf_text_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "test.pdf"
            build_test_pdf(pdf)

            result = PDFEngine().extract_text(pdf)

            self.assertEqual(result["pages"], 1)
            self.assertIn("DarLLM PDF Test", result["text"])

    def test_file_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            text_file = root / "notes.txt"
            text_file.write_text("This is a DarLLM university note.", encoding="utf-8")

            results = FileSearchEngine().search("university", root)

            self.assertTrue(results)
            self.assertEqual(results[0]["name"], "notes.txt")

    def test_file_ingest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "sample.txt"
            source.write_text("hello", encoding="utf-8")

            manager = FileManager(root)
            managed = root / "data" / "workspace"
            managed_source = managed / "sample.txt"
            managed_source.write_text("hello", encoding="utf-8")
            result = manager.ingest(managed_source)

            self.assertTrue(Path(result["path"]).exists())
            self.assertEqual(len(manager.list_files()), 1)


def test_compressed_page_respects_decoder_limit(tmp_path):
    import pytest
    from pypdf import apply_configuration, get_configuration
    from pypdf.errors import LimitReachedError

    workspace = tmp_path / "data" / "workspace"
    workspace.mkdir(parents=True)
    document = workspace / "compressed.pdf"
    build_test_pdf(document, compressed=True)
    engine = PDFEngine(tmp_path)
    assert "DarLLM PDF Test" in engine.extract_text(document)["text"]
    # Exercise the decompression cap without creating a large or malicious file.
    assert get_configuration().zlib_maximum_output_length > 0
    with apply_configuration(zlib_maximum_output_length=16), pytest.raises(LimitReachedError):
        engine.extract_text(document)


if __name__ == "__main__":
    unittest.main()
