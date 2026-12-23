"""Private PDF text extractor, run in a bounded child process without service credentials."""

import asyncio
import io
import json
import re
import resource
import sys
from pathlib import Path

MAX_PDF_BYTES = 256 * 1024
MAX_PDF_PAGES = 12
MAX_SOURCE_TEXT = 8000
PDF_SLOTS = asyncio.Semaphore(2)


async def extract_pdf(original: bytes) -> tuple[str, str]:
    if len(original) > MAX_PDF_BYTES or not original.startswith(b"%PDF-"):
        return "invalid", ""
    async with PDF_SLOTS:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(Path(__file__).resolve()), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env={},
        )
        try:
            async with asyncio.timeout(5):
                output, _ = await process.communicate(original)
        except TimeoutError:
            return "invalid", ""
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
        if process.returncode != 0:
            return "invalid", ""
        result = json.loads(output)
        return result["status"], result.get("text", "")


def parse_pdf(original: bytes) -> dict:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        doc = PdfReader(io.BytesIO(original), strict=True)
        if doc.is_encrypted:
            return {"status": "encrypted"}
        if len(doc.pages) > MAX_PDF_PAGES:
            return {"status": "too_large"}
        texts = [re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", page.extract_text()).strip() for page in doc.pages]
    except (PyPdfError, TypeError, ValueError, KeyError, RecursionError, UnicodeError):
        return {"status": "invalid"}
    if not any(texts):
        return {"status": "scanned"}
    content = "\f".join(texts)
    if len(content) > MAX_SOURCE_TEXT:
        return {"status": "too_large"}
    return {"status": "ok", "text": content}


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CPU, (3, 4))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (384 * 1024 * 1024, 384 * 1024 * 1024))
    raw = sys.stdin.buffer.read(MAX_PDF_BYTES + 1)
    print(json.dumps(parse_pdf(raw) if len(raw) <= MAX_PDF_BYTES else {"status": "too_large"}))
