"""Turn the approved 19-page review PDF into a matching PowerPoint deck."""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf
from pptx import Presentation
from pptx.util import Inches


def main() -> None:
    pdf_path = Path.home() / "Downloads" / "final year project" / "MediNote-AI - Major Project Review.pdf"
    output_path = pdf_path.with_suffix(".pptx")
    source = pymupdf.open(pdf_path)
    deck = Presentation()
    deck.slide_width = Inches(13.333333)
    deck.slide_height = Inches(7.5)
    for page in source:
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        picture = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
        slide.shapes.add_picture(
            io.BytesIO(picture.tobytes("png")), 0, 0,
            width=deck.slide_width, height=deck.slide_height,
        )
    deck.save(output_path)
    print(f"{output_path} ({len(deck.slides)} slides)")


if __name__ == "__main__":
    main()
