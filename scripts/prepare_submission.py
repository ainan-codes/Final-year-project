"""Create local, reviewable submission folders without uploading them."""

from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS = Path.home() / "Downloads"
BASE = "Team_10_MediNote-AI"
DEST = DOWNLOADS / "final year project" / f"{BASE}_submission"


def main() -> None:
    source_files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).split(b"\0")
    extras = ["frontend/scripts/record-submission-demo.cjs", "scripts/pdf_review_to_pptx.py"]
    tracked = {s.decode("utf-8") for s in source_files if s}
    files = sorted(tracked | set(extras))
    for folder in ("Project Report", "PPT", "Source Code", "Dataset", "Demo Video"):
        (DEST / folder).mkdir(parents=True, exist_ok=True)

    shutil.copy2(DOWNLOADS / "projectreport .pdf", DEST / "Project Report" / f"{BASE}.pdf")
    shutil.copy2(
        DOWNLOADS / "final year project" / "MediNote-AI - Major Project Review.pptx",
        DEST / "PPT" / f"{BASE}.pptx",
    )
    shutil.copy2(
        ROOT / "submission-preview" / "MediNote-AI-demo-preview.mp4",
        DEST / "Demo Video" / f"{BASE}.mp4",
    )
    (DEST / "Dataset" / f"{BASE}.txt").write_text(
        "MediNote-AI did not use a project training dataset.\n"
        "Speech recognition and language models are pretrained components.\n"
        "The project uses synthetic consultation fixtures for software tests and the demo; "
        "they are not a training or clinical validation dataset.\n",
        encoding="utf-8",
    )
    archive = DEST / "Source Code" / f"{BASE}.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for relative in files:
            path = ROOT / relative
            if path.is_file():
                zf.write(path, f"{BASE}/{relative}")
    print(DEST)
    for path in sorted(DEST.rglob("*")):
        if path.is_file():
            print(path.relative_to(DEST), path.stat().st_size)


if __name__ == "__main__":
    main()
