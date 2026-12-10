import io, os, sys, tempfile, zipfile
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import docx, openpyxl, pptx
from PIL import Image, ImageDraw, ImageFont
from studybot.readers import read_any

LONG = " ".join(["Sensors convert physical quantities into electrical signals for the controller."] * 8)


def build(d):
    f = {}
    doc = docx.Document()
    for h in ("Sensors", "Actuators"):
        doc.add_heading(h, 1); doc.add_paragraph(LONG)
    t = doc.add_table(rows=2, cols=2); t.cell(1, 1).text = "Encoder"
    b = io.BytesIO(); doc.save(b); f["a.docx"] = b.getvalue()
    pr = pptx.Presentation()
    for i in range(6):
        sl = pr.slides.add_slide(pr.slide_layouts[1]); sl.shapes.title.text = f"Slide {i} PID"; sl.placeholders[1].text = LONG
        sl.notes_slide.notes_text_frame.text = "integral term note"
    b = io.BytesIO(); pr.save(b); f["a.pptx"] = b.getvalue()
    wb = openpyxl.Workbook(); wb.active.title = "Motors"; wb.active.append(["Motor", "Torque"]); wb.active.append(["DC", 1.5])
    b = io.BytesIO(); wb.save(b); f["a.xlsx"] = b.getvalue()
    f["a.csv"] = b"name,value\nkp,1.2\n"
    f["a.html"] = ("<h1>Intro</h1><p>" + LONG + "</p><h2>Two</h2><p>" + LONG + "</p><script>alert(1)</script>").encode()
    f["a.md"] = ("# One\n" + LONG + "\n## Two\n" + LONG + "\n").encode()
    f["a.txt"] = LONG.encode()
    img = Image.new("RGB", (1400, 200), "white")
    ImageDraw.Draw(img).text((20, 20), "Transfer function of a first order system", fill="black", font=ImageFont.load_default(size=44))
    b = io.BytesIO(); img.save(b, "PNG"); f["a.png"] = b.getvalue()
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n in ("a.docx", "a.pptx", "a.csv"): z.writestr(n, f[n])
    f["bundle.zip"] = b.getvalue()
    return f


def test_readers():
    f = build(tempfile.mkdtemp())
    for n, data in f.items():
        secs, info = read_any(n, data)
        assert secs and info["chars"] > 10, n
    assert len(read_any("a.docx", f["a.docx"])[0]) == 2
    assert any("Encoder" in s.text for s in read_any("a.docx", f["a.docx"])[0]), "table text lost"
    assert any("integral term" in s.text for s in read_any("a.pptx", f["a.pptx"])[0]), "speaker notes lost"
    assert not any("alert" in s.text for s in read_any("a.html", f["a.html"])[0])
    assert "Transfer function" in read_any("a.png", f["a.png"])[0][0].text, "OCR failed"
    assert len(read_any("bundle.zip", f["bundle.zip"])[0]) >= 4
    for bad, why in (("x.doc", "old format"), ("x.mp3", "transcribed"), ("x.docx", "corrupted")):
        try:
            read_any(bad, b"notreal"); raise SystemExit("expected error " + bad)
        except ValueError as e:
            assert why in str(e), (bad, e)
    print("READERS PASSED")


if __name__ == "__main__":
    test_readers()
