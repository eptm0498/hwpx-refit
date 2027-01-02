"""Small synthetic XML fixtures checking the transformer, not example user documents."""
import os
import subprocess
import sys
import tempfile
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED
from xml.sax.saxutils import escape

import refit as r


def para(text, ident=0, style=0, extra=""):
    return (f'<p:p id="{ident}" styleIDRef="{style}" paraPrIDRef="{style}">'
            f'<p:run charPrIDRef="{style}">{extra}<p:t>{escape(text)}</p:t></p:run>'
            '<p:linesegarray/></p:p>')


def fixture(path, *bodies, header="<h/>", package="<package/>"):
    with ZipFile(path, "w") as z:
        z.writestr("mimetype", r.MIME)
        z.writestr("Contents/content.hpf", package)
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

    def test_hwpx_to_hwpx_preserves_text_and_warns_about_mixed_source_styles(self):
        from xml.etree import ElementTree as ET

        source = self.root / "reading.hwpx"
        out_dir = self.root / "results"
        out_dir.mkdir()
        result = out_dir / "reading_refit.hwpx"
        lines = [
            "비가 그친 운동장에는 작은 웅덩이가 남았다.",
            "",
            "12. 25.(금)까지 관찰 기록을 정리한다.",
            "1. 지문에서 직접 확인할 수 있는 내용을 고르시오.",
            "① 운동장에 웅덩이가 남았다.",
            "[해설] 첫 문장이 직접 근거다.",
        ]
        template = para("가상 제목", 100) + "".join(
            para(mark, ident=101+i, style=i+1) for i, mark in enumerate(r.MARKS)
        ) + para("가상 꼬리 문단", 105)
        fixture(self.t, template)
        cmd = [sys.executable, str(Path(r.__file__)), "--template", str(self.t)]
        ns = {"p": r.HP}
        for mixed in (False, True):
            with self.subTest(mixed=mixed):
                # Different IDs matter only if the run contains visible text.
                # Same-ID runs, blank runs, and section-only controls do not warn.
                question = (
                    '<p:p id="4" styleIDRef="0" paraPrIDRef="0">'
                    '<p:run charPrIDRef="0"><p:t>1. 지문에서 </p:t></p:run>'
                    f'<p:run charPrIDRef="{2 if mixed else 0}"><p:t>직접</p:t></p:run>'
                    '<p:run charPrIDRef="0"><p:t> 확인할 수 있는 내용을 고르시오.</p:t></p:run>'
                    '<p:run charPrIDRef="9"><p:t/></p:run></p:p>'
                )
                original_body = "".join(
                    question if i == 3 else para(line, ident=i+1)
                    for i, line in enumerate(lines))
                fixture(source, original_body)
                saved = {p: p.read_bytes() for p in (source, self.t)}
                warning = "원본 글자 서식이 섞인 문단 1개"
                check = subprocess.run(cmd + ["--check", str(source)],
                                       capture_output=True, encoding="utf-8", check=True)
                self.assertEqual(warning in check.stdout, mixed)
                self.assertIn("본문 3문단, 문항 1문단, 선지 1문단, 해설 1문단", check.stdout)
                self.assertFalse(result.exists())
                save = subprocess.run(cmd + ["--out", str(out_dir), str(source)],
                                      capture_output=True, encoding="utf-8", check=True)
                self.assertEqual(warning in save.stdout, mixed)
                with ZipFile(result) as z, ZipFile(self.t) as form:
                    root = ET.fromstring(z.read("Contents/section0.xml"))
                    paras = root.findall("p:p", ns)
                    actual = ["".join(t.text or "" for t in p.findall("p:run/p:t", ns))
                              for p in paras]
                    self.assertEqual(actual, ["가상 제목", *lines, "가상 꼬리 문단"])
                    self.assertEqual([p.attrib["paraPrIDRef"] for p in paras],
                                     ["0", "1", "1", "1", "2", "3", "4", "0"])
                    # Output uses the template's uniform question character style.
                    self.assertEqual([x.attrib["charPrIDRef"] for x in
                                      paras[4].findall("p:run", ns)], ["2"])
                    self.assertEqual(z.read("Contents/header.xml"),
                                     form.read("Contents/header.xml"))
                    self.assertEqual(z.read("Contents/content.hpf"),
                                     form.read("Contents/content.hpf"))
                    self.assertEqual(z.read("Preview/PrvText.txt").decode(),
                                     "\r\n".join(actual))
                self.assertEqual({p: p.read_bytes() for p in saved}, saved)
                result.unlink()

    def test_source_bottom_underline_positions_and_unknown_references(self):
        header = (f'<hh:head xmlns:hh="{r.HH}"><hh:refList><hh:charProperties>'
                  '<hh:charPr id="0"><hh:underline type="NONE"/></hh:charPr>'
                  '<hh:charPr id="7"><hh:underline type="BOTTOM"/></hh:charPr>'
                  '<hh:charPr id="8"><hh:underline type="BOTTOM"/></hh:charPr>'
                  '<hh:charPr id="9"><hh:underline type="TOP"/></hh:charPr>'
                  '<hh:charPr id="3"><hh:underline type="BOTTOM"/></hh:charPr>'
                  '<hh:charPr id="3"><hh:underline type="NONE"/></hh:charPr>'
                  '</hh:charProperties></hh:refList></hh:head>')
        template_header = header.replace('id="7"><hh:underline type="BOTTOM"',
                                         'id="7"><hh:underline type="NONE"')
        source = self.root / "underline.hwpx"
        output = self.root / "underline_refit.hwpx"
        prefix, marked = "복도 끝에서 ", "불빛이 한 번 깜박였다"
        explanation = "→ 횟수를 제한하는 표현은 한 번이다."
        def runs(*chunks):
            return ('<p:p id="1" paraPrIDRef="0">' +
                    ''.join(f'<p:run charPrIDRef="{style}"><p:t>{escape(text)}</p:t></p:run>'
                            for style, text in chunks) + '</p:p>')
        body = (runs((0, prefix), (7, marked[:4]), (8, marked[4:]), (0, ".")) +
                para(explanation, ident=2) + para(marked, ident=3) +
                para("", ident=4) + runs((7, marked)) +
                runs((42, "미확인"), (3, "중복"), (9, "위 선")) +
                runs((0, marked), (7, "🙂"), (0, marked)))
        fixture(source, body, header=header)
        fixture(self.t, para(r.BODY, style=7), header=template_header)
        original = source.read_bytes(), self.t.read_bytes()
        styles = r.underline_styles(r.xml(header.encode()))
        self.assertEqual(styles, {"0": False, "7": True, "8": True,
                                  "9": False, "3": None})
        parts = r.read_package(source.read_bytes())
        paragraphs = r.paragraphs(r.xml(parts["Contents/section0.xml"]))
        self.assertEqual(r.underline_spans(paragraphs[0], styles),
                         ([(len(prefix), len(prefix) + len(marked))], []))
        self.assertEqual(r.underline_spans(paragraphs[2], styles), ([], []))
        self.assertEqual(r.underline_spans(paragraphs[4], styles), ([(0, len(marked))], []))
        self.assertEqual(r.underline_spans(paragraphs[5], styles), ([], [(0, 5)]))
        self.assertEqual(r.underline_spans(paragraphs[6], styles),
                         ([(len(marked), len(marked) + 1)], []))
        for args in (("--check",), ("--out", self.root)):
            cli = self.run_cli("--template", self.t, *args, source)
            self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
            self.assertIn("원본 아래 밑줄이 확인된 문단 3개", cli.stdout)
            self.assertIn(f"1문단 {len(prefix)+1}~{len(prefix)+len(marked)}자", cli.stdout)
            self.assertIn(f"5문단 1~{len(marked)}자", cli.stdout)
            self.assertIn("원본 밑줄 설정을 판독할 수 없는 문단 1개", cli.stdout)
            self.assertIn("밑줄은 옮기지 않습니다", cli.stdout)
            self.assertNotIn(marked, cli.stdout)
            if args == ("--check",):
                self.assertFalse(output.exists())
        self.assertEqual(r.get_lines(output), [prefix + marked + ".", explanation,
                         marked, "", marked, "미확인중복위 선", marked + "🙂" + marked])
        self.assertEqual(r.read_package(output.read_bytes())["Contents/header.xml"],
                         template_header.encode())
        self.assertEqual((source.read_bytes(), self.t.read_bytes()), original)

    def test_output_underline_comparison_uses_template_header_and_inserted_range(self):
        def header(bottom, normal):
            return (f'<h:head xmlns:h="{r.HH}"><h:refList><h:charProperties>'
                    f'<h:charPr id="{bottom}"><h:underline type="BOTTOM"/></h:charPr>'
                    f'<h:charPr id="{normal}"><h:underline type="NONE"/></h:charPr>'
                    '</h:charProperties></h:refList></h:head>')

        def runs(ident, *chunks):
            return (f'<p:p id="{ident}" paraPrIDRef="0">' +
                    ''.join(f'<p:run charPrIDRef="{style}"><p:t>{escape(text)}</p:t></p:run>'
                            for style, text in chunks) + '</p:p>')

        source = self.root / "underline-diff.hwpx"
        output = self.root / "underline-diff_refit.hwpx"
        phrase = "불빛이 한 번 깜박였다"
        explanation = "→ 횟수를 제한하는 표현은 한 번이다."
        # ID 7 denotes a bottom line in the source but no line in the template.
        # The output must resolve references using the template's own header.
        fixture(source,
                runs(1, (8, "복도 끝에서 "), (7, phrase), (8, ".")) +
                para(explanation, 2, 8) +
                para("1. " + phrase, 3, 8) +
                runs(4, (8, "2. "), (7, phrase), (8, "를 찾으시오.")) +
                para("3. " + phrase, 5, 7),
                para("판독 불가", 6, 42) +
                para("[해설] 원문 밑줄 확인", 7, 7) + para("", 8, 8),
                header=header(7, 8))
        fixture(self.t, para("가상 제목", 10, 8) +
                para(r.BODY, 11, 7) + para("{{문항}}", 12, 8) +
                para("{{해설}}", 13, 99) + para("가상 꼬리", 14, 8),
                header=header(8, 7))
        originals = source.read_bytes(), self.t.read_bytes()
        expected = ("출력 XML 아래 밑줄 비교: 위치 일치 1문단, 누락 1문단 (원본 1번), "
                    "추가 2문단 (원본 3, 4번), 판독 불가 2문단 (원본 6, 7번)")
        for args in (("--check",), ("--out", self.root)):
            run = self.run_cli("--template", self.t, *args, source)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn(expected, run.stdout)
            self.assertIn("한글 렌더링 검사는 아닙니다", run.stdout)
            self.assertNotIn(phrase, run.stdout)
            if args == ("--check",):
                self.assertFalse(output.exists())
        self.assertEqual(r.get_lines(output), ["가상 제목", *r.get_lines(source), "가상 꼬리"])
        self.assertEqual(r.read_package(output.read_bytes())["Contents/header.xml"],
                         header(8, 7).encode())
        self.assertEqual((source.read_bytes(), self.t.read_bytes()), originals)

    def test_underline_interval_changes_at_different_positions(self):
        self.assertTrue(r.has_uncovered([(2, 4)], [(3, 5)]))
        self.assertTrue(r.has_uncovered([(3, 5)], [(2, 4)]))
        self.assertFalse(r.has_uncovered([(2, 4), (6, 7)], [(0, 8)]))
        self.assertFalse(r.has_uncovered([], [(0, 8)]))
        self.assertTrue(r.has_uncovered([(0, 8)], []))

    def test_mixed_style_warning_positions_follow_source_spine_and_blank_paragraphs(self):
        source = self.root / "mixed.hwpx"
        result = self.root / "mixed_refit.hwpx"
        package = ('<package><manifest><item id="b" href="section1.xml"/>'
                   '<item id="a" href="section0.xml"/></manifest>'
                   '<spine><itemref idref="b"/><itemref idref="a"/></spine></package>')

        def mixed(ident):
            return (f'<p:p id="{ident}" paraPrIDRef="0" styleIDRef="0">'
                    '<p:run charPrIDRef="0"><p:t>가상 </p:t></p:run>'
                    '<p:run charPrIDRef="2"><p:t>강조</p:t></p:run></p:p>')

        for extra in (0, 5):
            with self.subTest(extra=extra):
                # Section1 is first in the spine, but is written second in the ZIP.
                fixture(source, mixed(4) + "".join(mixed(i) for i in range(5, 5+extra)),
                        para("가상 일반", 1) + mixed(2) + para("", 3),
                        package=package)
                originals = (source.read_bytes(), self.t.read_bytes())
                expected = ("원본 글자 서식이 섞인 문단 2개: 원본 문단 번호 2, 4"
                            if not extra else
                            "원본 글자 서식이 섞인 문단 7개: 원본 문단 번호 2, 4, 5, 6, 7 (외 2개)")
                checks = []
                for args in (("--check",), ("--out", self.root)):
                    run = self.run_cli("--template", self.t, *args, source)
                    self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                    warning = next(line[line.index("원본 글자 서식이 섞인 문단"):]
                                   for line in run.stdout.splitlines()
                                   if "원본 글자 서식이 섞인 문단" in line)
                    self.assertIn(expected, warning)
                    self.assertIn("빈 문단 포함, 문서 순서", warning)
                    self.assertNotIn("가상 강조", warning)
                    checks.append(warning)
                    if args == ("--check",):
                        self.assertFalse(result.exists())
                self.assertEqual(checks[0], checks[1])
                self.assertEqual(r.get_lines(result),
                                 ["가상 일반", "가상 강조", "", "가상 강조"] +
                                 ["가상 강조"] * extra)
                self.assertEqual((source.read_bytes(), self.t.read_bytes()), originals)
                result.unlink()

    def test_failed_output_write_or_close_removes_only_new_incomplete_file(self):
        originals = {p: p.read_bytes() for p in (self.t, self.s)}
        real_open = Path.open

        class BrokenOutput:
            def __init__(self, file, failure):
                self.file, self.failure = file, failure

            def __enter__(self):
                return self

            def fileno(self):
                return self.file.fileno()

            def write(self, data):
                self.file.write(data[:12])
                if self.failure == "interrupt":
                    raise KeyboardInterrupt()
                if self.failure == "short":
                    return 12
                return len(data)

            def flush(self):
                self.file.flush()
                if self.failure == "flush":
                    raise OSError("synthetic flush failure")

            def __exit__(self, exc_type, exc, tb):
                self.file.close()
                if self.failure == "close":
                    raise OSError("synthetic close failure")

        for kind in ("short", "flush", "close", "interrupt"):
            with self.subTest(kind=kind):
                def open_test(path, *args, **kwargs):
                    f = real_open(path, *args, **kwargs)
                    if path == self.o and args and args[0] == "xb":
                        return BrokenOutput(f, kind)
                    return f

                with patch.object(Path, "open", open_test):
                    with self.assertRaises(KeyboardInterrupt if kind == "interrupt" else OSError):
                        r.convert(self.t, self.s, self.o)
                self.assertFalse(self.o.exists())
                self.assertEqual({p: p.read_bytes() for p in originals}, originals)

        self.o.write_bytes(b"existing output")
        with self.assertRaises(FileExistsError):
            r.convert(self.t, self.s, self.o)
        self.assertEqual(self.o.read_bytes(), b"existing output")

    def test_cleanup_preserves_a_replacement_at_the_output_path(self):
        replacement = self.root / "another-user-file"
        replacement.write_bytes(b"unrelated replacement")
        real_open = Path.open
        output_path = self.o

        class ReplacedOutput:
            def __init__(self, file):
                self.file = file

            def __enter__(self):
                return self.file

            def fileno(self):
                return self.file.fileno()

            def write(self, data):
                return self.file.write(data)

            def flush(self):
                self.file.flush()

            def __exit__(self, exc_type, exc, tb):
                self.file.close()
                os.replace(replacement, output_path)
                raise OSError("synthetic close failure after path replacement")

        def open_test(path, *args, **kwargs):
            f = real_open(path, *args, **kwargs)
            if path == output_path and args and args[0] == "xb":
                return ReplacedOutput(f)
            return f

        with patch.object(Path, "open", open_test):
            with self.assertRaises(OSError):
                r.convert(self.t, self.s, self.o)
        self.assertEqual(self.o.read_bytes(), b"unrelated replacement")

    def test_batch_output_cannot_become_a_missing_selected_input(self):
        # A missing CLI input must not be silently created by an earlier result.
        missing = self.root / "in_refit.hwpx"
        valid = self.root / "other.txt"
        valid.write_text("독립된 가상 원본", encoding="utf-8")
        original = {p: p.read_bytes() for p in (self.t, self.s, valid)}
        cmd = [sys.executable, str(Path(r.__file__)), "--template", str(self.t)]
        sources = list(map(str, (self.s, missing, valid)))
        check = subprocess.run(cmd + ["--check", "--check-folder", str(self.root)] + sources,
                               capture_output=True, encoding="utf-8")
        self.assertEqual(check.returncode, 1)
        self.assertIn("저장 이름이 선택한 원본 경로와 겹칩니다", check.stdout)
        self.assertEqual(set(self.root.iterdir()), set(original))
        save = subprocess.run(cmd + ["--out", str(self.root)] + sources,
                              capture_output=True, encoding="utf-8")
        self.assertEqual(save.returncode, 1)
        self.assertIn("저장 이름이 선택한 원본 경로와 겹칩니다", save.stdout)
        self.assertFalse(missing.exists())
        self.assertFalse((self.root / "in_refit_refit.hwpx").exists())
        output = self.root / "other_refit.hwpx"
        self.assertEqual(r.get_lines(output), ["독립된 가상 원본"])
        self.assertEqual(set(self.root.iterdir()), {*original, output})
        self.assertEqual({p: p.read_bytes() for p in original}, original)

    def test_cli_preview_picture_warning_matches_actual_output(self):
        # An actual one-pixel PNG, used only as a synthetic template marker.
        import base64
        image = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII="
        )
        root = Path(r.__file__).parent
        name = "Preview/PrvImage.png"
        for referenced in (False, True):
            with self.subTest(referenced=referenced):
                header = '<h thumbnail="../Preview/PrvImage.png"/>' if referenced else '<h/>'
                fixture(self.t, para(r.BODY), header=header)
                with ZipFile(self.t, "a") as z:
                    z.writestr(name, image)
                original = self.t.read_bytes()
                out = self.root / "in_refit.hwpx"
                cmd = [sys.executable, str(root / "refit.py"), "--template", str(self.t)]
                check = subprocess.run(cmd + ["--check", str(self.s)], capture_output=True,
                                       encoding="utf-8", check=True)
                self.assertEqual("미리보기 그림" in check.stdout, referenced)
                self.assertFalse(out.exists())
                save = subprocess.run(cmd + ["--out", str(self.root), str(self.s)], capture_output=True,
                                      encoding="utf-8", check=True)
                self.assertEqual("미리보기 그림" in save.stdout, referenced)
                self.assertEqual(self.t.read_bytes(), original)
                with ZipFile(out) as z:
                    self.assertEqual(name in z.namelist(), referenced)
                    self.assertIn("가 & 나", z.read("Preview/PrvText.txt").decode("utf-8"))
                    if referenced:
                        self.assertEqual(z.read(name), image)
                        self.assertEqual(z.read("Contents/header.xml").decode(), header)
                out.unlink()

    def open_mock_window(self, sources, out_dir):
        buttons = {}
        tk = ModuleType("tkinter")
        tk.Tk, tk.Text = Mock(), Mock()
        tk.variables = {}

        def string_var(value):
            variable = Mock()
            tk.variables[value] = variable
            return variable

        tk.StringVar = string_var
        tk.filedialog = SimpleNamespace(
            askopenfilename=Mock(return_value=str(self.t)),
            askopenfilenames=Mock(return_value=tuple(map(str, sources))),
            askdirectory=Mock(return_value=str(out_dir)),
        )

        def button(parent, *, text, command, **options):
            widget = Mock()
            widget.config(**options)
            buttons[text] = (widget, command)
            return widget

        tk.ttk = SimpleNamespace(Frame=Mock(), Label=Mock(), Button=button)
        with patch.dict(sys.modules, {"tkinter": tk}):
            r.window()
        return tk, buttons

    def test_window_check_without_output_folder_then_save(self):
        # Exercise the window's button callbacks without a graphical display.
        bad = self.root / "broken.hwpx"
        bad.write_bytes(b"not a package")
        out_dir = self.root / "results"
        out_dir.mkdir()
        originals = {p: p.read_bytes() for p in (self.t, self.s, bad)}
        tk, buttons = self.open_mock_window([self.s, bad], out_dir)
        check, run_check = buttons["저장 없이 먼저 검사"]
        save, run_save = buttons["변환하고 문단 대조하기"]
        check.config.assert_called_with(state="disabled")
        save.config.assert_called_with(state="disabled")
        buttons["1   양식 선택"][1]()
        check.config.assert_called_with(state="disabled")
        buttons["2   원본 선택"][1]()
        check.config.assert_called_with(state="normal")
        save.config.assert_called_with(state="disabled")
        run_check()
        messages = [call.args[1] for call in tk.Text.return_value.insert.call_args_list]
        self.assertTrue(any("in.txt" in m and "저장 안 함" in m for m in messages))
        self.assertTrue(any(m.startswith("확인") and "broken.hwpx" in m for m in messages))
        self.assertEqual(set(self.root.iterdir()), {*originals, out_dir})
        self.assertEqual(list(out_dir.iterdir()), [])
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)
        tk.filedialog.askdirectory.assert_not_called()
        check.config.assert_called_with(state="normal")
        save.config.assert_called_with(state="disabled")
        buttons["3   결과 폴더 (저장용)"][1]()
        save.config.assert_called_with(state="normal")
        run_save()
        self.assertEqual(list(out_dir.iterdir()), [out_dir / "in_refit.hwpx"])
        self.assertEqual(r.get_lines(out_dir / "in_refit.hwpx"), r.get_lines(self.s))

    def test_window_separates_paragraph_success_from_output_conflicts(self):
        txt = self.root / "기말.txt"
        hwpx = self.root / "기말.hwpx"
        txt.write_text("가상 첫 원본", encoding="utf-8")
        fixture(hwpx, para("다른 가상 원본"))
        out_dir = self.root / "results"
        out_dir.mkdir()
        tk, buttons = self.open_mock_window([txt, hwpx], out_dir)
        _, run_check = buttons["저장 없이 먼저 검사"]
        _, run_save = buttons["변환하고 문단 대조하기"]
        buttons["1   양식 선택"][1]()
        buttons["2   원본 선택"][1]()
        run_check()

        messages = [call.args[1] for call in tk.Text.return_value.insert.call_args_list]
        self.assertEqual(sum("저장 이름 충돌 가능" in msg for msg in messages), 2)
        status = tk.variables["모든 작업은 이 컴퓨터에서 진행해요."]
        status.set.assert_called_with("문단 대조 2/2개 통과   ·   저장 이름 충돌 가능 1건   ·   저장 안 함")
        self.assertEqual(list(out_dir.iterdir()), [])

        buttons["3   결과 폴더 (저장용)"][1]()
        run_save()
        target = out_dir / "기말_refit.hwpx"
        self.assertEqual(list(out_dir.iterdir()), [target])
        self.assertEqual(r.get_lines(target), r.get_lines(txt))
        self.assertNotEqual(r.get_lines(target), r.get_lines(hwpx))
        status.set.assert_called_with("2개 중 1개 저장   ·   아래 사유를 확인해 주세요.")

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

    def test_style_counts_match_applied_styles_and_report_missing_markers(self):
        lines = ["본문", "", "3.5점", "1.질문", "2)문항", "① 선택", "[정답] ①"]
        self.s.write_text("\n".join(lines), encoding="utf-8")
        for full in (True, False):
            with self.subTest(full=full):
                markers = para(r.BODY, 1, 1)
                if full:
                    markers += para("{{문항}}", 2, 2) + para("{{선지}}", 3, 3) + para("{{해설}}", 4, 4)
                fixture(self.t, markers)
                out = self.root / "in_refit.hwpx"
                originals = (self.t.read_bytes(), self.s.read_bytes())
                check = self.run_cli("--template", self.t, "--check", self.s)
                self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
                expected = ("본문 3문단, 문항 2문단, 선지 1문단, 해설 1문단" if full
                            else "본문 7문단, 문항 0문단, 선지 0문단, 해설 0문단")
                self.assertIn(expected, check.stdout)
                self.assertEqual("본문 대체" in check.stdout, not full)
                if not full:
                    self.assertIn("문항 2문단, 선지 1문단, 해설 1문단", check.stdout)
                self.assertFalse(out.exists())
                save = self.run_cli("--template", self.t, "--out", self.root, self.s)
                self.assertEqual(save.returncode, 0, save.stdout + save.stderr)
                self.assertIn(expected, save.stdout)
                parts = r.read_package(out.read_bytes())
                rows = r.paragraphs(r.xml(parts["Contents/section0.xml"]))
                self.assertEqual([r.plain(p) for p in rows], lines)
                self.assertEqual([p.getAttribute("paraPrIDRef") for p in rows],
                                 ["1", "1", "1", "2", "2", "3", "4"] if full else ["1"] * 7)
                self.assertEqual((self.t.read_bytes(), self.s.read_bytes()), originals)
                out.unlink()

    def test_reject_numbered_selected_template_markers_without_saving(self):
        self.s.write_text("1. 질문", encoding="utf-8")
        for heading in ("NUMBER", "BULLET", "OUTLINE"):
            header = f'<h><paraPr id="2"><heading type="{heading}"/></paraPr></h>'
            for marker in (r.BODY, "{{문항}}"):
                with self.subTest(heading=heading, marker=marker):
                    # When the question marker is absent, the body style is used instead.
                    body = (para(r.BODY, 1, 2) if marker == r.BODY
                            else para(r.BODY, 1, 1) + para(marker, 2, 2))
                    fixture(self.t, body, header=header)
                    original = self.t.read_bytes()
                    out = self.root / "in_refit.hwpx"
                    for mode in (("--check",), ("--out", self.root)):
                        result = self.run_cli("--template", self.t, *mode, self.s)
                        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                        self.assertIn(marker, result.stdout)
                        self.assertIn("자동 번호", result.stdout)
                        self.assertFalse(out.exists())
                        self.assertEqual(self.t.read_bytes(), original)

    def test_literal_numbers_and_unused_template_heading_preserved(self):
        header = '<h><paraPr id="2"><heading type="NUMBER"/></paraPr></h>'
        fixture(self.t, para("고정 제목", 9, 2) + para(r.BODY, 1, 1)
                + para("{{선지}}", 2, 2) + para("{{문항}}", 3, 3), header=header)
        self.s.write_text("일반 문장\n1. 질문", encoding="utf-8")
        check = self.run_cli("--template", self.t, "--check", self.s)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertFalse((self.root / "in_refit.hwpx").exists())
        r.convert(self.t, self.s, self.o)
        parts = r.read_package(self.o.read_bytes())
        rows = r.paragraphs(r.xml(parts["Contents/section0.xml"]))
        self.assertEqual([r.plain(p) for p in rows], ["고정 제목", "일반 문장", "1. 질문"])
        self.assertEqual([p.getAttribute("paraPrIDRef") for p in rows], ["2", "1", "3"])
        self.assertEqual(parts["Contents/header.xml"].decode("utf-8"), header)

    def test_decimal_and_dotted_date_use_body_style(self):
        lines = ["3.5점은 본문", "  12.25.부터 시작", "1.질문", "2)질문",
                 "문제 3 설명", "[4번] 설명", "① 보기", "[정답] ①"]
        self.s.write_text("\n".join(lines), encoding="utf-8")
        fixture(self.t, "".join(para(m, i, i) for i, m in enumerate(r.MARKS, 1)))
        result = subprocess.run([sys.executable, str(Path(r.__file__).resolve()),
                                 "--template", str(self.t), str(self.s), "--out", str(self.root)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        output = self.root / "in_refit.hwpx"
        rows = r.paragraphs(r.xml(r.read_package(output.read_bytes())["Contents/section0.xml"]))
        self.assertEqual([r.plain(p) for p in rows], lines)
        self.assertEqual([int(p.getAttribute("styleIDRef")) for p in rows],
                         [1, 1, 2, 2, 2, 2, 3, 4])

    def test_spaced_dates_use_body_style_without_hiding_questions(self):
        lines = ["12. 25.(금)까지 제출", "12. 25.부터 시작", "12.25.부터 시작",
                 "  2. 29. (목) 행사", "04. 30. 까지 신청", "3.5점은 본문",
                 "1. 질문", "1. 2보다 큰 수를 찾으세요", "2)질문", "1. 2. 문제",
                 "4. 31.부터 (유효하지 않은 날짜)", "13. 1.(월) 문항",
                 "① 보기", "[정답] ①"]
        self.s.write_text("\n".join(lines), encoding="utf-8")
        fixture(self.t, "".join(para(m, i, i) for i, m in enumerate(r.MARKS, 1)))
        originals = (self.t.read_bytes(), self.s.read_bytes())
        output = self.root / "in_refit.hwpx"
        check = self.run_cli("--template", self.t, "--check", self.s)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertIn("본문 6문단, 문항 6문단, 선지 1문단, 해설 1문단", check.stdout)
        self.assertFalse(output.exists())
        save = self.run_cli("--template", self.t, "--out", self.root, self.s)
        self.assertEqual(save.returncode, 0, save.stdout + save.stderr)
        self.assertIn("본문 6문단, 문항 6문단, 선지 1문단, 해설 1문단", save.stdout)
        rows = r.paragraphs(r.xml(r.read_package(output.read_bytes())["Contents/section0.xml"]))
        self.assertEqual([r.plain(p) for p in rows], lines)
        self.assertEqual([p.getAttribute("paraPrIDRef") for p in rows],
                         ["1"] * 6 + ["2"] * 6 + ["3", "4"])
        self.assertEqual((self.t.read_bytes(), self.s.read_bytes()), originals)

    def test_multiple_sections(self):
        s = self.root / "parts.hwpx"
        fixture(s, para("앞"), para("뒤"))
        fixture(self.t, para("표지"), para(r.BODY, 8))
        r.convert(self.t, s, self.o)
        self.assertEqual(r.get_lines(self.o), ["표지", "앞", "뒤"])

    def test_spine_order_in_output_and_preview(self):
        source = self.root / "source.hwpx"
        manifest = ('<opf:manifest><opf:item id="header" href="Contents/header.xml"/>'
                    '<opf:item id="a" href="Contents/section0.xml"/>'
                    '<opf:item id="b" href="./section1.xml"/></opf:manifest>')
        package = ('<opf:package xmlns:opf="http://www.idpf.org/2007/opf/">' + manifest +
                   '<opf:spine><opf:itemref idref="header"/><opf:itemref idref="b"/>'
                   '<opf:itemref idref="a"/></opf:spine></opf:package>')
        fixture(source, para("첫"), para("둘"), package=package)
        fixture(self.t, para(r.BODY), para("표지"), package=package)
        self.assertEqual(r.convert(self.t, source, self.o), 2)
        with ZipFile(self.o) as z:
            self.assertEqual(z.read("Contents/content.hpf").decode(), package)
            output = z.read("Contents/section0.xml").decode()
            self.assertLess(output.index("둘"), output.index("첫"))
            self.assertEqual(z.read("Preview/PrvText.txt").decode(), "표지\r\n둘\r\n첫")

    def test_invalid_explicit_spine_stops_before_save(self):
        source = self.root / "source.hwpx"
        for refs in (("a",), ("a", "missing"), ("a", "b", "a"), ()):
            with self.subTest(refs=refs):
                spine = "".join(f'<itemref idref="{ref}"/>' for ref in refs)
                package = ('<package><manifest><item id="a" href="section0.xml"/>'
                           '<item id="b" href="section1.xml"/></manifest>'
                           f'<spine>{spine}</spine></package>')
                fixture(source, para("첫"), para("둘"), package=package)
                with self.assertRaisesRegex(r.FormatError, "구역 순서"):
                    r.convert(self.t, source, self.o)
                self.assertFalse(self.o.exists())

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

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(Path(r.__file__).resolve()), *map(str, args)],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, check=False,
        )

    def test_cli_check_has_no_writes_and_continues_after_a_failure(self):
        unsupported = self.root / "table.hwpx"
        fixture(unsupported, para("표", extra="<p:tbl/>"))
        originals = {p.name: p.read_bytes() for p in self.root.iterdir()}
        result = self.run_cli("--template", self.t, "--check", unsupported, self.s)
        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR table.hwpx", result.stdout)
        self.assertIn("OK in.txt", result.stdout)
        self.assertIn("5문단 대조 완료 (저장 안 함)", result.stdout)
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, originals)

    def test_cli_corrupt_lzma_archive_does_not_abort_batch(self):
        if r.lzma is None:
            self.skipTest("optional LZMA module unavailable")
        from zipfile import ZIP_LZMA
        import struct

        good = self.root / "compressed.hwpx"
        fixture(good, para("정상 원문"))
        with ZipFile(good) as original:
            entries = {name: original.read(name) for name in original.namelist()}
        with ZipFile(good, "w", compression=ZIP_LZMA) as z:
            for name, data in entries.items():
                z.writestr(name, data)
        self.assertEqual(r.get_lines(good), ["정상 원문"])

        broken = self.root / "damaged.hwpx"
        raw = bytearray(good.read_bytes())
        # Damage the first entry's LZMA properties without touching the ZIP
        # directory, so this fails at decompression rather than ZIP parsing.
        filename_len, extra_len = struct.unpack_from("<HH", raw, 26)
        data_start = 30 + filename_len + extra_len
        raw[data_start + 4] = 255
        broken.write_bytes(raw)
        with self.assertRaisesRegex(r.FormatError, "압축을 읽을 수 없다면"):
            r.get_lines(broken)

        originals = {p: p.read_bytes() for p in (self.t, broken, good, self.s)}
        check = self.run_cli("--template", self.t, "--check", broken, good, self.s)
        self.assertEqual(check.returncode, 1, check.stderr)
        self.assertIn("ERROR damaged.hwpx", check.stdout)
        self.assertIn("OK compressed.hwpx", check.stdout)
        self.assertIn("OK in.txt", check.stdout)
        self.assertNotIn("Traceback", check.stderr)
        self.assertEqual(list(self.root.glob("*_refit.hwpx")), [])
        save = self.run_cli("--template", self.t, "--out", self.root, broken, good, self.s)
        self.assertEqual(save.returncode, 1, save.stderr)
        self.assertIn("ERROR damaged.hwpx", save.stdout)
        self.assertIn("OK compressed_refit.hwpx", save.stdout)
        self.assertIn("OK in_refit.hwpx", save.stdout)
        self.assertNotIn("Traceback", save.stderr)
        self.assertFalse((self.root / "damaged_refit.hwpx").exists())
        self.assertEqual(r.get_lines(self.root / "compressed_refit.hwpx"), ["정상 원문"])
        self.assertEqual(r.get_lines(self.root / "in_refit.hwpx"), r.get_lines(self.s))
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)

    def test_cli_invalid_encoding_preserves_originals_and_continues_batch(self):
        cp949 = self.root / "legacy.txt"
        cp949.write_bytes("한글 문장".encode("cp949"))
        invalid = self.root / "invalid.txt"
        invalid.write_bytes(b"\xff\xfe\x00")
        valid = self.root / "valid.txt"
        valid.write_bytes("가나다\r\n\r\n1. 질문\r\n".encode("utf-8-sig"))
        sources = [cp949, invalid, valid]
        originals = {p: p.read_bytes() for p in [self.t, *sources]}
        expected = "UTF-8 텍스트를 읽을 수 없습니다. 원본은 그대로 두고 UTF-8로 다른 이름으로 저장한 뒤 다시 시도하세요."
        for source in sources[:2]:
            with self.subTest(source=source.name):
                with self.assertRaisesRegex(r.FormatError, "UTF-8 텍스트"):
                    r.get_lines(source)

        check = self.run_cli("--template", self.t, "--check", *sources)
        self.assertEqual(check.returncode, 1)
        self.assertEqual(check.stdout.count(expected), 2)
        self.assertIn("ERROR legacy.txt", check.stdout)
        self.assertIn("ERROR invalid.txt", check.stdout)
        self.assertIn("OK valid.txt", check.stdout)
        self.assertEqual(list(self.root.glob("*_refit.hwpx")), [])
        saved = self.run_cli("--template", self.t, "--out", self.root, *sources)
        self.assertEqual(saved.returncode, 1)
        self.assertEqual(saved.stdout.count(expected), 2)
        out = self.root / "valid_refit.hwpx"
        self.assertEqual(list(self.root.glob("*_refit.hwpx")), [out])
        self.assertEqual(r.get_lines(out), ["가나다", "", "1. 질문"])
        with ZipFile(out) as z:
            self.assertIn("가나다", z.read("Contents/section0.xml").decode("utf-8"))
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)

    def test_cli_check_warns_when_different_sources_share_output_name(self):
        marked = self.root / "in.hwpx"
        fixture(marked, para("다른 문서"))
        unique = self.root / "unique.txt"
        unique.write_text("고유 이름", encoding="utf-8")
        out = self.root / "in_refit.hwpx"
        out.write_bytes(b"keep existing output")
        sources = [self.s, marked, unique]
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}

        result = self.run_cli("--template", self.t, "--check", *sources)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("저장 이름 충돌 가능: in_refit.hwpx"), 2)
        unique_line = next(line for line in result.stdout.splitlines() if "unique.txt" in line)
        self.assertNotIn("저장 이름 충돌", unique_line)
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, before)

        saved = self.run_cli("--template", self.t, "--out", self.root, *sources)
        self.assertEqual(saved.returncode, 1)
        self.assertEqual(out.read_bytes(), before[out.name])
        self.assertEqual(r.get_lines(self.root / "unique_refit.hwpx"), ["고유 이름"])

    def test_cli_check_folder_warns_only_for_existing_destination_without_writing(self):
        folder = self.root / "outputs"
        folder.mkdir()
        old = folder / "in_refit.hwpx"
        old.write_bytes(b"existing file")
        other = self.root / "other.txt"
        other.write_text("별도 원본", encoding="utf-8")

        result = self.run_cli("--template", self.t, "--check", "--check-folder", folder, self.s, other)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("저장 경로에 이미 존재: in_refit.hwpx", result.stdout)
        self.assertNotIn("저장 경로에 이미 존재: other_refit.hwpx", result.stdout)
        self.assertEqual(list(folder.iterdir()), [old])
        self.assertEqual(old.read_bytes(), b"existing file")

        invalid = self.run_cli("--template", self.t, "--out", folder, "--check-folder", folder, other)
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(list(folder.iterdir()), [old])

    def test_check_warns_about_case_only_names(self):
        other = self.root / "IN.hwpx"
        fixture(other, para("대소문자"))
        results = list(r.check_batch(self.t, iter([self.s, other])))
        self.assertEqual(len(results), 2)
        self.assertTrue(all(ok and "저장 이름 충돌 가능" in msg for ok, msg in results))

    def test_cli_rejects_template_as_source_and_continues_batch(self):
        fixture(self.t, para("고정 제목") + para(r.BODY))
        original = {p: p.read_bytes() for p in (self.t, self.s)}
        sources = [self.t, self.s]
        expected = "양식 파일이 원본에도 선택되었습니다."
        for mode in ("--check", "--out"):
            args = [mode] if mode == "--check" else [mode, self.root]
            with self.subTest(mode=mode):
                result = self.run_cli("--template", self.t, *args, *sources)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("ERROR form.hwpx", result.stdout)
                self.assertIn(expected, result.stdout)
                self.assertIn("OK in" + (".txt" if mode == "--check" else "_refit.hwpx"), result.stdout)
                self.assertFalse((self.root / "form_refit.hwpx").exists())
                if mode == "--check":
                    self.assertEqual(list(self.root.glob("*_refit.hwpx")), [])
                else:
                    self.assertEqual(r.get_lines(self.root / "in_refit.hwpx"),
                                     ["고정 제목"] + r.get_lines(self.s))
                self.assertEqual({p: p.read_bytes() for p in original}, original)

    def test_same_template_file_under_another_path_is_rejected(self):
        alias = self.root / "alias.hwpx"
        try:
            os.link(self.t, alias)
        except OSError:
            self.skipTest("Hard links are unavailable on this filesystem")
        before = self.t.read_bytes()
        result = self.run_cli("--template", self.t, "--out", self.root, alias, self.s)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("ERROR alias.hwpx", result.stdout)
        self.assertIn("양식 파일이 원본에도 선택되었습니다.", result.stdout)
        self.assertFalse((self.root / "alias_refit.hwpx").exists())
        self.assertEqual(r.get_lines(self.root / "in_refit.hwpx"), r.get_lines(self.s))
        self.assertEqual(alias.read_bytes(), before)
        self.assertEqual(self.t.read_bytes(), before)

    def test_cli_check_validates_template_and_excludes_output_mode(self):
        ok = self.run_cli("--template", self.t, "--check", self.s)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        conflict = self.run_cli("--template", self.t, "--check", "--out", self.root, self.s)
        self.assertEqual(conflict.returncode, 2)
        fixture(self.t, para("표식 없음"))
        invalid = self.run_cli("--template", self.t, "--check", self.s)
        self.assertEqual(invalid.returncode, 1)
        self.assertIn("ERROR in.txt", invalid.stdout)
        self.assertFalse((self.root / "in_refit.hwpx").exists())


if __name__ == "__main__":
    unittest.main()
