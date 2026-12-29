"""Re-theme the user supplied 19-slide review PDF with MediLab project facts.

The source remains untouched. Text is removed from the PDF drawing layer while
its original vector layout, shapes, colors, and Carlito font are retained.
"""

from __future__ import annotations

import pathlib

import pymupdf


DOWNLOADS = pathlib.Path.home() / "Downloads"
SOURCE = next(DOWNLOADS.glob("CoreMind*Review.pdf"))
OUTPUT_DIR = DOWNLOADS / "final year project"
OUTPUT = OUTPUT_DIR / "MediNote-AI - Major Project Review.pdf"
FONT_DIR = pathlib.Path(__file__).resolve().parent / "fonts"
INK = (0.08, 0.08, 0.08)
WHITE = (1, 1, 1)
TEAL = (0.055, 0.46, 0.43)
GRAY = (0.92, 0.92, 0.92)


def fit_line(font: pymupdf.Font, text: str, width: float, size: float) -> float:
    while font.text_length(text, fontsize=size) > width and size > 9:
        size -= 0.5
    return size


def write(page, bold_font, regular_font, text, rect, size=20, bold=False, align="left", color=INK):
    x, y, w, h = rect
    font = bold_font if bold else regular_font
    name = "MedBold" if bold else "MedRegular"
    lines = []
    for paragraph in text.split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        line = ""
        for word in words:
            trial = f"{line} {word}".strip()
            if line and font.text_length(trial, fontsize=size) > w:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
    while (len(lines) * size * 1.12 > h or any(font.text_length(line, fontsize=size) > w for line in lines)) and size > 9:
        size -= 0.5
        lines = []
        for paragraph in text.split("\n"):
            line = ""
            for word in paragraph.split():
                trial = f"{line} {word}".strip()
                if line and font.text_length(trial, fontsize=size) > w:
                    lines.append(line)
                    line = word
                else:
                    line = trial
            lines.append(line)
    top = y + max(0, (h - len(lines) * size * 1.12) / 2)
    for i, line in enumerate(lines):
        offset = 0 if align == "left" else (w - font.text_length(line, fontsize=size)) / (2 if align == "center" else 1)
        page.insert_text((x + offset, top + size * (i * 1.12 + 0.9)), line, fontsize=size, fontname=name, color=color)


def title(page, bf, rf, text, number):
    write(page, bf, rf, text, (35, 34, 890, 48), 36, True, "center")
    write(page, bf, rf, str(number), (35, 501, 35, 18), 12)


def panel(page, bf, rf, heading, content, y, height=61):
    write(page, bf, rf, heading, (79, y, 790, 26), 20, True)
    write(page, bf, rf, content, (79, y + 24, 805, height - 22), 18)


def bullet(page, bf, rf, text, y, size=18):
    write(page, bf, rf, "• " + text, (79, y, 800, 43), size)


def module(page, bf, rf, number, subtitle, gap, built, tech, steps):
    title(page, bf, rf, "PROJECT MODULES", number)
    write(page, bf, rf, subtitle, (68, 97, 815, 35), 25, True)
    write(page, bf, rf, "Research gap. " + gap, (68, 140, 810, 50), 18)
    write(page, bf, rf, "What We Built", (68, 197, 330, 28), 20, True)
    write(page, bf, rf, "Technologies", (610, 197, 260, 28), 20, True)
    for i, line in enumerate(built):
        write(page, bf, rf, "• " + line, (68, 232 + i * 31, 490, 26), 16)
    for i, line in enumerate(tech):
        write(page, bf, rf, "• " + line, (610, 232 + i * 31, 260, 26), 16)
    write(page, bf, rf, "Workflow", (68, 369, 200, 28), 20, True)
    width = 134 if len(steps) == 5 else 158
    starts = [68, 232, 396, 560, 724] if len(steps) == 5 else [68, 289, 510, 731]
    for x, step in zip(starts, steps):
        write(page, bf, rf, step, (x, 400, width, 52), 16, False, "center", WHITE)


def table(page, bf, rf, headers, rows, xs, ys, widths, row_height=43, size=16):
    for j, head in enumerate(headers):
        write(page, bf, rf, head, (xs[j], ys, widths[j], row_height), size, True, color=WHITE)
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            write(page, bf, rf, value, (xs[j], ys + row_height + i * row_height, widths[j], row_height), size, j == 0)


def workflow_image(page, bf, rf, x, heading, steps):
    page.draw_rect(pymupdf.Rect(x, 102, x + 424, 309), color=WHITE, fill=WHITE, overlay=True)
    write(page, bf, rf, heading, (x + 15, 118, 394, 28), 20, True, "center", TEAL)
    for i, step in enumerate(steps):
        y = 155 + i * 39
        page.draw_rect(pymupdf.Rect(x + 28, y, x + 396, y + 31), color=(0.72, 0.72, 0.72), fill=WHITE, width=0.8)
        write(page, bf, rf, step, (x + 38, y + 2, 348, 26), 15, i == 0, "center")
        if i < len(steps) - 1:
            page.draw_line((x + 212, y + 31), (x + 212, y + 39), color=TEAL, width=1.3)


def generate():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open(SOURCE)
    if len(document) != 19:
        raise ValueError("Unexpected review PDF slide count")
    if True:
        paths = {"bold": FONT_DIR / "Carlito-Bold.ttf", "regular": FONT_DIR / "Carlito-Regular.ttf"}
        bf = pymupdf.Font(fontfile=str(paths["bold"]))
        rf = pymupdf.Font(fontfile=str(paths["regular"]))
        for page in document:
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        if span["text"].strip():
                            page.add_redact_annot(pymupdf.Rect(span["bbox"]), fill=False)
            page.apply_redactions(images=0, graphics=0, text=0)
            page.insert_font(fontname="MedBold", fontfile=str(paths["bold"]))
            page.insert_font(fontname="MedRegular", fontfile=str(paths["regular"]))

        p = document[0]
        # The owner confirmed that the original college identity and emblems apply.
        write(p, bf, rf, "ANJUMAN INSTITUTE OF TECHNOLOGY AND MANAGEMENT", (120, 29, 720, 34), 26, True, "center")
        write(p, bf, rf, "Anjumanabad, Bhatkal - 581320 (Affiliated to VTU, Belagavi)", (170, 60, 620, 20), 17, False, "center")
        write(p, bf, rf, "Department of Computer Science and Engineering", (170, 82, 620, 25), 20, False, "center")
        write(p, bf, rf, "Major Project Review, 2026-2027", (170, 105, 620, 26), 20, True, "center")
        write(p, bf, rf, "MEDINOTE-AI", (120, 188, 720, 45), 33, True, "center")
        write(p, bf, rf, "AI-POWERED CLINICAL AMBIENT SCRIBING", (92, 229, 776, 45), 33, True, "center")
        write(p, bf, rf, "& DIGITAL CONSULTATION PLATFORM", (120, 272, 720, 40), 30, True, "center")
        write(p, bf, rf, "Under the guidance of\nDr. Daniel Fransis Selvaraj J", (65, 373, 330, 87), 17)
        write(p, bf, rf, "Presented by\nMohammed Ainan (2AB23CS043)\nMohammed Samaan (2AB23CS048)\nSinan Manna (2AB23CS051)\nRawahah (2AB23CS063)", (446, 359, 435, 120), 17)

        p = document[1]; title(p, bf, rf, "ABSTRACT", 2)
        panel(p, bf, rf, "The problem.", "Clinic visits create lengthy audio and scattered notes. A missed medicine or unclear report can delay review.", 102)
        panel(p, bf, rf, "Our solution.", "MediLab turns doctor-patient speech into editable notes, a reviewed prescription and a signed PDF report.", 178)
        panel(p, bf, rf, "Speech pipeline.", "Groq Whisper handles cloud transcription; local Whisper preserves an offline path for recorded speech.", 254)
        panel(p, bf, rf, "Clinical safety.", "Extraction keeps only current doctor orders. Patient history, questions and stopped medicines remain context.", 330)
        panel(p, bf, rf, "Validation.", "415 backend tests and 50 Chromium browser tests passed in the last full validation run.", 416)

        p = document[2]; title(p, bf, rf, "INTRODUCTION", 3)
        panel(p, bf, rf, "Background.", "Outpatient consultations contain symptoms, tests, advice and prescriptions that must stay linked to the right patient.", 112, 59)
        panel(p, bf, rf, "Existing workflow.", "Manual note taking competes with the conversation. Long audio can also hit cloud limits or lose connectivity.", 207, 59)
        panel(p, bf, rf, "Proposed system.", "MediLab combines a clinic dashboard, streaming or uploaded audio, clinician review, reports and QR verification.", 299, 59)
        panel(p, bf, rf, "Scope.", "This project covers a single-clinic workflow, provider fallback, long consultation chunking and grounded extraction.", 391, 59)

        p = document[3]; title(p, bf, rf, "PROBLEM STATEMENT & OBJECTIVES", 4)
        write(p,bf,rf,"Clinicians need dependable documentation when conversations are long, multilingual or interrupted by an API error.",(79,110,800,58),19)
        write(p,bf,rf,"Objectives",(79,184,250,30),23,True)
        for y,s in zip([224,265,307,349,390,432],[
            "Capture live speech and accept long uploaded recordings.",
            "Keep transcription available through provider or network failures.",
            "Extract only current clinician-stated medicines and regimens.",
            "Let clinicians edit the transcript and prescription before signing.",
            "Generate patient-linked PDF reports with QR verification.",
            "Measure behavior with synthetic text, audio, API and browser tests."]): bullet(p,bf,rf,s,y)

        p=document[4];title(p,bf,rf,"COMPARATIVE ANALYSIS",5)
        table(p,bf,rf,["Feature","Manual charting","Cloud-only scribe","MediLab"],[
            ["Capture","Typed during visit","Cloud transcript","Live and uploaded audio"],
            ["Long audio","Manual review","Provider limits","Chunked background job"],
            ["Offline path","Paper or local text","Unavailable","Local Whisper and rules"],
            ["Medication review","Clinician-written","Model suggestion risk","Doctor-order grounding"],
            ["Report","Manual export","Vendor dependent","Signed PDF and QR"],
            ["Patient linkage","Chart files","Varies","Visit-linked records"],
        ],[73,247,434,668],106,[166,175,220,209],51,15)

        module(document[5],bf,rf,6,"Module 1. Patient chart and consultation capture",
               "Clinical details need one visit record from intake through report signing.",
               ["Search or register a patient.","Record live or upload audio.","Edit the transcript before extraction."],
               ["Next.js dashboard","FastAPI and SQLite","WebSocket recording"],
               ["Select chart","Start visit","Capture audio","Review text","Save visit"])
        module(document[6],bf,rf,7,"Module 2. Speech transcription and fallback",
               "A provider rate limit can interrupt a long consultation unless each chunk has a backup.",
               ["Stream uploads to a background job.","Rotate working cloud keys.","Continue failed chunks locally."],
               ["Groq Whisper","Local faster-whisper","Progress polling"],
               ["Upload audio","Split chunks","Try cloud","Use local"])
        module(document[7],bf,rf,8,"Module 3. Clinical extraction and reports",
               "Patient history and model output must not become an unreviewed prescription.",
               ["Extract current doctor orders only.","Keep stopped medicines excluded.","Sign PDF and verify with QR."],
               ["Groq / Gemini","Strict clinical parser","ReportLab PDF"],
               ["Read text","Check orders","Review Rx","Build PDF","Verify QR"])

        p=document[8];title(p,bf,rf,"METHODOLOGY",9)
        for y,head,body in [
            (105,"1. Capture","Register or select a patient, then record live speech, upload audio or enter text."),
            (177,"2. Transcribe","Split long audio; use cloud STT with local Whisper for failed chunks."),
            (249,"3. Extract","Filter clinical statements and check every drug against spoken clinician orders."),
            (321,"4. Review","Let the clinician correct the transcript, diagnosis and medication schedule."),
            (393,"5. Validate","Sign the PDF, verify its checksum by QR, and run synthetic API and UI tests."),
        ]:
            write(p,bf,rf,head,(125,y,160,28),18,True)
            write(p,bf,rf,body,(240,y,640,47),17)

        p=document[9];title(p,bf,rf,"PRESCRIPTION GROUNDING",10)
        write(p,bf,rf,"Current doctor order + exact spoken regimen = draft prescription",(100,113,760,50),23,True,"center",WHITE)
        table(p,bf,rf,["Conversation item","Handling rule","Output"],[
            ["Doctor orders drug","Keep stated name and dose","Draft Rx row"],
            ["Patient mentions old drug","Keep as history only","No new Rx row"],
            ["Doctor stops drug","Remove active order","Excluded"],
        ],[76,300,660],198,[215,350,245],39,16)
        bullet(p,bf,rf,"Missing strength or duration stays unspecified.",371,16)
        bullet(p,bf,rf,"Provider text cannot add an unspoken medicine.",405,16)
        bullet(p,bf,rf,"Clinician review is required before signing.",439,16)

        p=document[10];title(p,bf,rf,"SYSTEM ARCHITECTURE",11)
        for rect,txt,color in [
            ((86,92,232,60),"Clinic web app\nNext.js",WHITE),((627,92,232,60),"Clinical API\nFastAPI",WHITE),
            ((86,204,747,65),"Patient + visit workflow | authentication | background jobs",WHITE),
            ((45,317,269,63),"Speech\nGroq + local Whisper",INK),
            ((337,317,286,63),"Extraction\nGroq + Gemini + rules",INK),
            ((646,317,269,63),"Review and PDF\nReportLab + QR",INK),
            ((45,427,269,55),"SQLite patient and visit data",WHITE),
            ((337,427,578,55),"Stored signed PDF and public QR integrity check",WHITE),
        ]: write(p,bf,rf,txt,rect,17,True,"center",color)

        p=document[11];title(p,bf,rf,"WORKFLOW DIAGRAM",12)
        boxes=[(69,99,"Select patient"),(285,99,"Record or upload"),(502,99,"Transcribe audio"),(718,99,"Review transcript"),
               (69,213,"Continue visit"),(285,213,"Provider OK?"),(502,213,"Try backup STT"),(718,213,"Split long audio"),
               (69,352,"Extract note"),(285,352,"Review medicines"),(502,352,"Sign PDF"),(718,352,"Verify QR")]
        for x,y,label in boxes: write(p,bf,rf,label,(x,y,171,74),16,False,"center",WHITE)
        write(p,bf,rf,"Yes",(247,227,55,24),13,True,"center")
        write(p,bf,rf,"No: use another provider or local Whisper",(481,303,333,28),13,True,"center")
        write(p,bf,rf,"A failed chunk continues locally; the clinician checks all output before signing.",(70,453,820,28),16)

        p=document[12];title(p,bf,rf,"TOOLS AND TECHNOLOGIES USED",13)
        table(p,bf,rf,["Layer","Technologies"],[
            ["Frontend","Next.js, React and TypeScript"],["Backend","FastAPI and Python"],
            ["Speech to text","Groq Whisper and local faster-whisper"],["Clinical extraction","Groq, Gemini and strict parser"],
            ["Local model option","Ollama when installed and running"],["Database","SQLite; PostgreSQL supported"],
            ["Report and storage","ReportLab PDF, QR, local files"],["Evaluation","pytest, Vitest and Playwright"],
        ],[73,300],105,[210,590],41,16)

        tests=[
            ("TEST CASES: PATIENT AND CONSULTATION","1. Patient chart",["Register and search a patient","Link visit to correct chart","Review history before report"],"2. Capture",["Record microphone speech","Pause and resume session","Upload 60-minute MP3"]),
            ("TEST CASES: AUDIO AND FALLBACK","3. Speech transcription",["Check English and Hinglish audio","Switch language mid-recording","Keep hour-end audio chunk"],"4. Provider failures",["Rotate cloud keys on errors","Retry failed chunks locally","Keep prior transcript in order"]),
            ("TEST CASES: EXTRACTION AND REPORT","5. Clinical grounding",["Reject patient old medicines","Exclude stopped prescriptions","Preserve later new orders"],"6. Report integrity",["Review and sign PDF","Verify QR and checksum","Hide clinical data on QR page"]),
        ]
        for index,(head,left_title,left,right_title,right) in enumerate(tests,13):
            p=document[index];title(p,bf,rf,head,index+1)
            workflow_image(p,bf,rf,46,left_title,left)
            workflow_image(p,bf,rf,490,right_title,right)
            write(p,bf,rf,left_title,(46,321,420,28),20,True)
            write(p,bf,rf,right_title,(490,321,420,28),20,True)
            for j,item in enumerate(left[:2]): write(p,bf,rf,f"TC-{index*2+j-25:02d}. {item}. Passed on synthetic data.",(46,357+j*54,420,40),15)
            for j,item in enumerate(right[:2]): write(p,bf,rf,f"TC-{index*2+j-23:02d}. {item}. Passed on synthetic data.",(490,357+j*54,420,40),15)
            write(p,bf,rf,"Synthetic checks; clinical accuracy requires clinician-labeled recordings.",(150,472,660,24),15,False,"center")

        p=document[16];title(p,bf,rf,"RESULT ANALYSIS",17)
        for x,big,small,note in [(68,"415/415","backend tests","Last full suite"),(358,"50/50","browser tests","Chromium end to end"),(650,"60 min","audio handling","Upload and live buffer")]:
            write(p,bf,rf,big,(x,173,240,79),62,True,"center",TEAL)
            write(p,bf,rf,small,(x,251,240,31),19,True,"center")
            write(p,bf,rf,note,(x,280,240,25),16,False,"center")
        write(p,bf,rf,"The hour-length tests verify handling and continuity, not real-world clinical accuracy.",(125,370,710,29),18,False,"center")
        write(p,bf,rf,"A clinician must review each transcript, medicine and final report before use.",(125,420,710,29),18,False,"center")

        p=document[17];title(p,bf,rf,"CONCLUSION",18)
        for y,s in zip([103,145,187,250,313,355],[
            "MediLab links patient charts, consultation speech, prescriptions and reports.",
            "Live recording and hour-long uploaded audio use a reviewable transcription path.",
            "Cloud errors can switch to local Whisper; extraction falls back to a strict local parser.",
            "Only clinician-stated current orders become draft medicines; stopped drugs are excluded.",
            "Signed PDF reports carry a QR link to a privacy-safe integrity check.",
            "Synthetic tests pass; measured clinical accuracy needs real labeled evaluation.",
        ]): bullet(p,bf,rf,s,y,18)
        p=document[18];write(p,bf,rf,"THANK YOU",(150,225,660,110),76,True,"center");write(p,bf,rf,"19",(35,501,35,18),12)

        document.set_metadata({"title":"MediNote-AI - Major Project Review","subject":"AI-Powered Clinical Ambient Scribing and Digital Consultation Platform"})
        document.save(OUTPUT, garbage=4, deflate=True)
    print(OUTPUT)
    print("slides",len(document))


if __name__ == "__main__":
    generate()
