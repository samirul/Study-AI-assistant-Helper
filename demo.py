"""pypdf text extraction, fixing Symbol fonts tagged /SymbolSetEncoding."""
from pypdf import PdfReader
from pypdf.generic import NameObject

import argparse
import logging
from collections import Counter
 
 
 
def _fix_resources(resources, seen):
    """Fix fonts in a resource dictionary, including those of nested forms."""
    if resources is None:
        return
    resources = resources.get_object()
 
    fonts = resources.get("/Font")
    if fonts is not None:
        for ref in fonts.get_object().values():
            font = ref.get_object()
            if (font.get("/Encoding") == "/SymbolSetEncoding"
                    and "Symbol" in str(font.get("/BaseFont", ""))):
                # Changes the in-memory copy only; the file is not modified.
                font[NameObject("/Encoding")] = NameObject("/Symbol")
 
    xobjects = resources.get("/XObject")
    if xobjects is not None:
        for ref in xobjects.get_object().values():
            obj = ref.get_object()
            if obj.get("/Subtype") == "/Form" and id(obj) not in seen:
                seen.add(id(obj))
                _fix_resources(obj.get("/Resources"), seen)
 
 
def extract_pages(source):
    """Return one text string per page. `source` is a path or binary stream."""
    reader = PdfReader(source)
    seen = set()
    texts = []
    for page in reader.pages:
        _fix_resources(page.get("/Resources"), seen)
        texts.append(page.extract_text())
    return texts


def unfixed_pages(path):
    """Extract without the fix, with pypdf's warnings muted."""
    log = logging.getLogger("pypdf")
    old_level = log.level
    log.setLevel(logging.CRITICAL)
    try:
        return [page.extract_text() for page in PdfReader(path).pages]
    finally:
        log.setLevel(old_level)
 
 
def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pdf")
    parser.add_argument("-o", "--output", help="save the corrected text here")
    args = parser.parse_args()
 
    before = unfixed_pages(args.pdf)
    after = extract_pages(args.pdf)
 
    changed = 0
    for number, (old, new) in enumerate(zip(before, after), 1):
        if old != new:
            changed += 1
            gained = Counter(new) - Counter(old)
            print(f"page {number}: {''.join(sorted(gained)) or '(layout only)'}")
    print(f"{changed} of {len(after)} pages changed")
 
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write("\n\f\n".join(after))
        print(f"corrected text saved to {args.output}")
 
 
if __name__ == "__main__":
    main()