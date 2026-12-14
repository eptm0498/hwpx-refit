"""Small synthetic XML fixtures checking the transformer, not example user documents."""
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED
from xml.sax.saxutils import escape

import refit as r


def para(text, ident=0, style=0, extra=""):
    return (f'<p:p id="{ident}" styleIDRef="{style}" paraPrIDRef="{style}">'
            f'<p:run charPrIDRef="{style}">{extra}<p:t>{escape(text)}</p:t></p:run>'
            '<p:linesegarray/></p:p>')


def fixture(path, *bodies, header="<h/>"):
    with ZipFile(path, "w") as z:
        z.writestr("mimetype", r.MIME)
        z.writestr("Contents/content.hpf", "<package/>")
        z.writestr("Contents/header.xml", header)
        z.writestr("Preview/PrvText.txt", "OLD")
        z.writestr("BinData/placeholder.bin", b"unchanged")
        for i, body in enumerate(bodies):
            z.writestr(f"Contents/section{i}.xml",
                       f'<s:sec xmlns:s="{r.HS}" xmlns:p="{r.HP}">{body}</s:sec>')


class RefitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.t = self.root / "form.hwpx"
        self.s = self.root / "in.txt"
        self.o = self.root / "out.hwpx"
        self.s.write_text("가 & 나\n\n1. <보기>\n① 맞음\n[정답] ①", encoding="utf-8-sig")
        fixture(self.t, para(r.BODY, extra="<p:secPr/><p:ctrl><p:colPr/></p:ctrl>"))

    def test_preserve_text_and_controls(self):
        before = self.t.read_bytes()
        self.assertEqual(r.convert(self.t, self.s, self.o), 5)
        self.assertEqual(r.get_lines(self.o), r.get_lines(self.s))
        self.assertEqual(before, self.t.read_bytes())
        with ZipFile(self.o) as z:
            self.assertEqual(z.namelist()[0], "mimetype")
            self.assertEqual(z.getinfo("mimetype").compress_type, ZIP_STORED)
            self.assertEqual(z.read("BinData/placeholder.bin"), b"unchanged")
            self.assertNotIn(b"OLD", z.read("Preview/PrvText.txt"))
            doc = r.xml(z.read("Contents/section0.xml"))
            for name in ["secPr", "colPr"]:
                self.assertEqual(len(doc.getElementsByTagNameNS(r.HP, name)), 1)
            self.assertFalse(doc.getElementsByTagNameNS(r.HP, "linesegarray"))

    def test_style_mapping_and_static_paragraphs(self):
        fixture(self.t, para("위", 9) + "".join(para(m, i, i) for i, m in enumerate(r.MARKS, 1))
                + para("아래", 10))
        r.convert(self.t, self.s, self.o)
        rows = r.paragraphs(r.xml(r.read_package(self.o.read_bytes())["Contents/section0.xml"]))
        self.assertEqual([r.plain(p) for p in rows], ["위", *r.get_lines(self.s), "아래"])
        self.assertEqual([int(p.getAttribute("styleIDRef")) for p in rows], [0, 1, 1, 2, 3, 4, 0])
        self.assertEqual(len({p.getAttribute("id") for p in rows}), len(rows))

    def test_multiple_sections(self):
        s = self.root / "parts.hwpx"
        fixture(s, para("앞"), para("뒤"))
        fixture(self.t, para("표지"), para(r.BODY, 8))
        r.convert(self.t, s, self.o)
        self.assertEqual(r.get_lines(self.o), ["표지", "앞", "뒤"])

    def test_marker_split_across_runs(self):
        fixture(self.t, para(r.BODY).replace(r.BODY, '{{</p:t></p:run><p:run charPrIDRef="2"><p:t>본문}}'))
        self.assertEqual(r.convert(self.t, self.s, self.o), 5)

    def test_do_not_drop_unsupported_content(self):
        s = self.root / "rich.hwpx"
        for code in ("<p:tbl/>", "<p:pic/>", "<p:equation/>", "<p:ctrl><p:endNote/></p:ctrl>"):
            fixture(s, para("글", extra=code))
            with self.assertRaises(r.FormatError):
                r.convert(self.t, s, self.o)
            self.assertFalse(self.o.exists())

    def test_refuse_automatic_numbers(self):
        source = self.root / "list.hwpx"
        fixture(source, para("첫째"), header='<h><paraPr id="0"><heading type="NUMBER"/></paraPr></h>')
        with self.assertRaises(r.FormatError):
            r.convert(self.t, source, self.o)

    def test_missing_or_duplicate_marker(self):
        for body in (para("없음"), para(r.BODY) * 2):
            fixture(self.t, body)
            with self.assertRaises(r.FormatError):
                r.convert(self.t, self.s, self.o)

    def test_no_overwrite(self):
        original = self.t.read_bytes()
        with self.assertRaises(FileExistsError):
            r.convert(self.t, self.s, self.t)
        self.assertEqual(self.t.read_bytes(), original)

    def test_bad_archive_and_xml(self):
        with self.assertRaises(r.FormatError):
            r.read_package(b"plain")
        with self.assertRaises(r.FormatError):
            r.xml(b'<!DOCTYPE r><r/>')
        with ZipFile(self.o, "w") as z:
            z.writestr("../file", b"x")
        with self.assertRaises(r.FormatError):
            r.read_package(self.o.read_bytes())

    def test_batch_handles_bad_input(self):
        bad = self.root / "blank.txt"
        bad.write_text(" ")
        results = list(r.batch(self.t, [bad, self.s, self.s], self.root))
        self.assertEqual([ok for ok, _ in results], [False, True, False])


if __name__ == "__main__":
    unittest.main()
