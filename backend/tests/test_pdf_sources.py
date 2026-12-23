import asyncio
import base64
import io
from uuid import uuid4

from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.main import app
from app.pdf_extract import extract_pdf
from app.retrieval import chunks
from pilot_azure_fixture import ENVIRONMENT
from test_live_retrieval import install_pilot, refresh_index
from test_live_team_requests import workspace  # pytest fixture


def make_pdf(pages, *, encrypted=False):
    name = NameObject
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"),
                                               name("/BaseFont"): name("/Helvetica")}))
    for text in pages:
        page = writer.add_blank_page(width=600, height=800)
        page[name("/Resources")] = DictionaryObject({name("/Font"): DictionaryObject({name("/F1"): font})})
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 12 Tf 40 740 Td ({text}) Tj ET".encode())
        page[name("/Contents")] = writer._add_object(content)
    if encrypted:
        writer.encrypt("fictional-fixture-password")
    target = io.BytesIO()
    writer.write(target)
    return target.getvalue()


def test_pdf_bounded_worker_preserves_pages_and_rejects_unreadable_files():
    raw = make_pdf(["Title", ENVIRONMENT])
    assert asyncio.run(extract_pdf(raw)) == ("ok", f"Title\f{ENVIRONMENT}")
    assert asyncio.run(extract_pdf(make_pdf([""]))) == ("scanned", "")
    assert asyncio.run(extract_pdf(make_pdf(["Title"], encrypted=True))) == ("encrypted", "")
    assert asyncio.run(extract_pdf(make_pdf(["Title"] * 13))) == ("too_large", "")
    assert asyncio.run(extract_pdf(b"%PDF-foo")) == ("invalid", "")
    [cover, passage] = chunks(f"Title\f{ENVIRONMENT}")
    assert cover.start == 0 and passage.start == 6 and passage.excerpt == ENVIRONMENT


def test_pdf_ingest_and_page_citation_on_real_local_database(workspace, monkeypatch):
    f = workspace
    azure = install_pilot(monkeypatch, f["db"].base_url)
    owner, teammate, outsider = (f["sessions"][role] for role in ("alex", "priya", "outsider"))
    original = make_pdf(["Environment guide", ENVIRONMENT])
    payload = {"project_id": f["project"], "title": "Environment guide PDF", "pdf": base64.b64encode(original).decode()}
    with TestClient(app) as api:
        url = "/v1/documents/ingest-pdf"
        assert api.post(url, headers=outsider, json=payload).status_code == 404
        assert api.post(url, headers=teammate, json=payload).status_code == 403
        uploaded = api.post(url, headers=owner, json=payload)
        assert uploaded.status_code == 201, uploaded.text
        assert api.post(url, headers=owner, json=payload).status_code == 409
        source_id = uploaded.json()["id"]
        assert refresh_index(f, azure).ready == 1
        response = api.post("/v1/ask", headers={**teammate, "Idempotency-Key": str(uuid4())},
                            json={"project_id": f["project"], "question": "Why separate staging and prod?"})
        assert response.status_code == 200, response.text
        [citation] = response.json()["citations"]
        assert citation["page"] == 2 and citation["excerpt"] == ENVIRONMENT and citation["source_id"] == source_id
        text = api.get(f"/v1/sources/{source_id}", headers=teammate).json()["content"]
        assert text[citation["start"]:citation["end"]] == ENVIRONMENT
        assert api.get(f"/v1/sources/{source_id}", headers=outsider).status_code == 404
        original_direct = f["db"].get("/rest/v1/original_pdf_sources", headers={**teammate, "apikey": f["key"]})
        assert original_direct.status_code == 404
