"""Isolated PDF text extraction. Receives bytes on stdin, emits page strings on stdout."""
import json
import sys
import unicodedata


MAX_PAGES = 60
MAX_TEXT = 180000


class PDFError(ValueError):
    """Only fixed error codes may cross the parser process boundary."""


def extract(raw):
    import pymupdf
    if not raw.startswith(b'%PDF-') or len(raw) > 6 * 1024 * 1024:
        raise ValueError()
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        if not pdf.is_pdf or pdf.page_count < 1:
            raise ValueError()
        if pdf.needs_pass:
            raise PDFError('PDF_PASSWORD')
        if pdf.page_count > MAX_PAGES:
            raise PDFError('PDF_PAGE_LIMIT')
        pages = []
        size = 0
        for page in pdf:
            text = page.get_text("text", sort=True)
            text = unicodedata.normalize("NFC", text.replace("\0", " "))
            text = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
            size += len(text)
            if size > MAX_TEXT:
                raise PDFError('PDF_TEXT_LIMIT')
            pages.append(text)
        if sum(c.isalnum() for s in pages for c in s) < 10:
            raise PDFError('PDF_NO_TEXT')
        return pages


if __name__ == '__main__':
    try:
        output = extract(sys.stdin.buffer.read(6 * 1024 * 1024 + 1))
    except PDFError as exc:
        output = {"error": str(exc)}
    except Exception:
        sys.exit(2)
    sys.stdout.buffer.write(json.dumps(output, ensure_ascii=False).encode())
