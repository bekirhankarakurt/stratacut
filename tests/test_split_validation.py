from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

import fitz
import pytest

from backend.app.core.errors import ValidationError
from backend.app.services.pdf_service import _pages_to_export

PAGE_COUNT = 6


def _pdf_bytes(pages: int = PAGE_COUNT) -> bytes:
    doc = fitz.open()
    for i in range(pages):
        doc.new_page(width=200, height=280).insert_text((40, 80), f"page {i + 1}")
    data = doc.tobytes()
    doc.close()
    return data


def _encrypted_pdf_bytes(user_pw: str) -> bytes:
    with fitz.open(stream=_pdf_bytes(2), filetype="pdf") as doc:
        return doc.tobytes(
            encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner-test", user_pw=user_pw
        )


def _png_bytes() -> bytes:
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 20, 20))
    pix.clear_with(255)
    return pix.tobytes("png")


def _page_texts(path: Path) -> list[str]:
    with fitz.open(path) as doc:
        return [page.get_text().strip() for page in doc]


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    path = tmp_path / "out"
    path.mkdir()
    return path


def _post(url: str, body: bytes, content_type: str) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=body, headers={"Content-Type": content_type})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status, json.load(res)
    except urllib.error.HTTPError as e:
        with e:
            return e.code, json.load(e)


def _upload(base_url: str, filename: str, data: bytes) -> tuple[int, dict]:
    boundary = "stratacut-test-boundary"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    )
    body = head.encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return _post(
        f"{base_url}/api/pdf/open", body, f"multipart/form-data; boundary={boundary}"
    )


def _split(base_url: str, out_dir: Path, **fields: object) -> tuple[int, dict]:
    status, opened = _upload(base_url, "doc.pdf", _pdf_bytes())
    assert status == 200
    assert opened["pageCount"] == PAGE_COUNT
    payload = {"sectionNo": 1, "outputDir": str(out_dir), **fields}
    return _post(
        f"{base_url}/api/pdf/{opened['id']}/split",
        json.dumps(payload).encode(),
        "application/json",
    )


@pytest.mark.parametrize(
    ("start", "end", "excluded", "expected"),
    [
        (1, 6, None, [1, 2, 3, 4, 5, 6]),
        (2, 4, [], [2, 3, 4]),
        (3, 3, None, [3]),
        (2, 6, [4, 6, 4], [2, 3, 5]),
    ],
)
def test_pages_to_export(
    start: int, end: int, excluded: list[int] | None, expected: list[int]
) -> None:
    assert _pages_to_export(start, end, excluded, PAGE_COUNT) == expected


@pytest.mark.parametrize(
    ("start", "end", "excluded"),
    [
        (4, 2, None),
        (0, 3, None),
        (-2, 3, None),
        (1, 7, None),
        (7, 7, None),
        (2, 4, [1]),
        (2, 4, [5]),
        (2, 4, [3, 0]),
        (2, 4, [2, 3, 4]),
    ],
)
def test_pages_to_export_rejects(start: int, end: int, excluded: list[int] | None) -> None:
    with pytest.raises(ValidationError):
        _pages_to_export(start, end, excluded, PAGE_COUNT)


def test_split_contiguous_range(base_url: str, out_dir: Path) -> None:
    status, body = _split(base_url, out_dir, startPage=2, endPage=4)
    assert status == 200
    assert body["filename"] == "bolum_001_sayfa_2-4.pdf"
    assert (body["startPage"], body["endPage"]) == (2, 4)
    assert _page_texts(out_dir / body["filename"]) == ["page 2", "page 3", "page 4"]


def test_split_with_exclusions_and_lead_pages(base_url: str, out_dir: Path) -> None:
    status, body = _split(
        base_url,
        out_dir,
        startPage=1,
        endPage=6,
        excludedPages=[3],
        firstPage=5,
        secondPage=2,
    )
    assert status == 200
    assert body["filename"] == "bolum_001_sayfa_1-2+4-6.pdf"
    assert _page_texts(out_dir / body["filename"]) == [
        "page 5",
        "page 2",
        "page 1",
        "page 4",
        "page 6",
    ]


@pytest.mark.parametrize(
    "fields",
    [
        {"startPage": 4, "endPage": 2},
        {"startPage": 0, "endPage": 2},
        {"startPage": -1, "endPage": 2},
        {"startPage": 1, "endPage": 7},
        {"startPage": "abc", "endPage": 2},
        {"startPage": 1.5, "endPage": 2},
        {"startPage": 2, "endPage": 4, "excludedPages": [1]},
        {"startPage": 2, "endPage": 4, "excludedPages": [5]},
        {"startPage": 2, "endPage": 4, "excludedPages": [2, 3, 4]},
        {"startPage": 2, "endPage": 4, "excludedPages": [3], "firstPage": 3},
        {"startPage": 2, "endPage": 4, "firstPage": 5},
        {"startPage": 2, "endPage": 4, "firstPage": 3, "secondPage": 3},
        {"splitMode": "basket", "basketPages": []},
        {"splitMode": "basket", "basketPages": [1, 7]},
    ],
)
def test_split_rejects_bad_pages(base_url: str, out_dir: Path, fields: dict) -> None:
    status, body = _split(base_url, out_dir, **fields)
    assert status == 422
    assert body["detail"]
    assert list(out_dir.iterdir()) == []


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("notes.txt", _pdf_bytes(1)),
        ("empty.pdf", b""),
        ("tiny.pdf", b"%PDF-1.7\n"),
        ("text.pdf", b"this is plain text, not a PDF document\n" * 4),
        ("header-only.pdf", b"%PDF-1.7\n" + b"garbage " * 20),
        ("image.pdf", _png_bytes()),
    ],
)
def test_upload_rejects_non_pdf(
    base_url: str, workdir: Path, filename: str, data: bytes
) -> None:
    status, body = _upload(base_url, filename, data)
    assert status == 422
    assert str(workdir) not in body["detail"]
    assert list((workdir / "sessions").iterdir()) == []


def test_open_path_rejects_non_pdf_and_keeps_file(base_url: str, tmp_path: Path) -> None:
    fake = tmp_path / "fake.pdf"
    fake.write_bytes(b"this is plain text, not a PDF document\n" * 4)
    status, _ = _post(
        f"{base_url}/api/pdf/open-path",
        json.dumps({"path": str(fake)}).encode(),
        "application/json",
    )
    assert status == 422
    assert fake.exists()


def test_upload_rejects_password_protected_pdf(base_url: str, workdir: Path) -> None:
    status, body = _upload(base_url, "locked.pdf", _encrypted_pdf_bytes("user-test"))
    assert status == 422
    assert "parola" in body["detail"]
    assert list((workdir / "sessions").iterdir()) == []


def test_open_path_rejects_password_protected_pdf(base_url: str, tmp_path: Path) -> None:
    locked = tmp_path / "locked.pdf"
    locked.write_bytes(_encrypted_pdf_bytes("user-test"))
    status, body = _post(
        f"{base_url}/api/pdf/open-path",
        json.dumps({"path": str(locked)}).encode(),
        "application/json",
    )
    assert status == 422
    assert "parola" in body["detail"]
    assert locked.exists()


def test_pdf_without_open_password_still_opens(base_url: str) -> None:
    # Only an owner password: any reader opens it without asking.
    status, body = _upload(base_url, "restricted.pdf", _encrypted_pdf_bytes(""))
    assert status == 200
    assert body["pageCount"] == 2
