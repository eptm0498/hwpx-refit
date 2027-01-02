"""HWPX Refit — put plain paragraphs into a user-supplied Hancom template."""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
import zlib
from collections import Counter
from pathlib import Path
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

# Python builds without optional LZMA support can still handle normal HWPX ZIPs.
try:
    import lzma
except ImportError:
    lzma = None

ZIP_READ_ERRORS = (BadZipFile, RuntimeError, EOFError, OSError, zlib.error)
if lzma is not None:
    ZIP_READ_ERRORS += (lzma.LZMAError,)

HH = "http://www.hancom.co.kr/hwpml/2011/head"
HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"
HS = "http://www.hancom.co.kr/hwpml/2011/section"
MIME = b"application/hwp+zip"
BODY = "{{본문}}"
MARKS = (BODY, "{{문항}}", "{{선지}}", "{{해설}}")
SECTION = re.compile(r"Contents/section(\d+)\.xml")
MAX_TOTAL = 64 * 1024 * 1024
MAX_XML = 8 * 1024 * 1024
MAX_ROWS = 20000


class FormatError(ValueError):
    """A document is malformed or would lose information during conversion."""


def xml(raw):
    if len(raw) > MAX_XML:
        raise FormatError("XML 파일 하나는 8 MiB 이하여야 합니다.")
    try:
        decoded = raw.decode("utf-8-sig")
        if "<!DOCTYPE" in decoded or "<!ENTITY" in decoded or "\0" in decoded:
            raise FormatError("지원하지 않는 XML 선언입니다.")
        return minidom.parseString(decoded)
    except (UnicodeError, ExpatError, RecursionError) as exc:
        raise FormatError("UTF-8 XML을 읽을 수 없습니다.") from exc


def read_package(data):
    """Read in memory, without extracting archive paths to disk."""
    if len(data) > MAX_TOTAL:
        raise FormatError("입력 파일은 64 MiB 이하여야 합니다.")
    try:
        with ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            if len(names) > 2048 or len({s.casefold() for s in names}) != len(names):
                raise FormatError("중복된 항목이 있거나 파일이 너무 많습니다.")
            if sum(it.file_size for it in z.infolist()) > MAX_TOTAL:
                raise FormatError("압축을 푼 문서는 64 MiB 이하여야 합니다.")
            for item in z.infolist():
                name = item.filename
                if name.startswith("/") or "\\" in name or ":" in name or ".." in name.split("/"):
                    raise FormatError("지원하지 않는 내부 파일 경로입니다.")
                if item.flag_bits & 1 or name.lower().startswith(("scripts/", "history/", "meta-inf/signatures")):
                    raise FormatError("암호·스크립트·변경 이력·서명이 있는 문서는 지원하지 않습니다.")
            parts = {s: z.read(s) for s in names}
    except ZIP_READ_ERRORS as exc:
        raise FormatError("정상적인 HWPX 파일을 선택해 주세요. 압축을 읽을 수 없다면 한글에서 다른 이름으로 저장해 주세요.") from exc
    if parts.get("mimetype", b"").strip() != MIME or not {
        "Contents/header.xml", "Contents/content.hpf", "Contents/section0.xml"
    }.issubset(parts):
        raise FormatError("한글에서 HWPX 형식으로 다시 저장해 주세요.")
    return parts


def load(path):
    if path.stat().st_size > MAX_TOTAL:
        raise FormatError("입력 파일은 64 MiB 이하여야 합니다.")
    return path.read_bytes()


def sections(parts):
    """Resolve document order from the package spine, not ZIP filenames."""
    names = {name for name in parts if SECTION.fullmatch(name)}
    root = xml(parts["Contents/content.hpf"]).documentElement

    def children(node, tag):
        return [child for child in elements(node)
                if child.localName == tag and child.namespaceURI == root.namespaceURI]

    manifests, spines = children(root, "manifest"), children(root, "spine")
    if not manifests and not spines and root.localName == "package" and not elements(root):
        # Compatibility with older minimal packages that declare no order.
        return sorted(names, key=lambda name: int(SECTION.fullmatch(name).group(1)))

    def invalid():
        return FormatError("HWPX 구역 순서를 확인할 수 없습니다. 한글에서 다시 저장해 주세요.")

    if root.localName != "package" or len(manifests) != 1 or len(spines) != 1:
        raise invalid()
    by_id = {}
    for item in children(manifests[0], "item"):
        ident, href = item.getAttribute("id"), item.getAttribute("href")
        if not ident or not href or ident in by_id:
            raise invalid()
        href = href.removeprefix("./")
        if "/" not in href:
            href = "Contents/" + href
        by_id[ident] = href

    ordered, seen = [], set()
    for itemref in elements(spines[0]):
        if itemref.localName != "itemref" or itemref.namespaceURI != root.namespaceURI:
            raise invalid()
        href = by_id.get(itemref.getAttribute("idref"))
        if href == "Contents/header.xml":
            continue
        if href not in names or href in seen:
            raise invalid()
        ordered.append(href)
        seen.add(href)

    if seen != names:
        raise invalid()
    return ordered


def elements(node):
    return [c for c in node.childNodes if c.nodeType == Node.ELEMENT_NODE]


def is_hp(node, name):
    return node.namespaceURI == HP and node.localName == name


def paragraphs(doc):
    root = doc.documentElement
    if root.namespaceURI != HS or root.localName != "sec":
        raise FormatError("한글 구역 형식을 확인해 주세요.")
    result = elements(root)
    if any(not is_hp(p, "p") for p in result):
        raise FormatError("구역에 지원하지 않는 개체가 있습니다.")
    return result


def text_nodes(p):
    return [t for r in elements(p) if is_hp(r, "run") for t in elements(r) if is_hp(t, "t")]


def plain(p):
    return "".join(n.data for t in text_nodes(p) for n in t.childNodes
                   if n.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE))


def validate_plain(p, index):
    def reject(node):
        raise FormatError(f"{index}번째 문단의 {node.localName} 개체를 안전하게 옮길 수 없습니다. "
                          "일반 텍스트로 정리한 뒤 다시 시도하세요.")

    for run in elements(p):
        if is_hp(run, "linesegarray"):
            continue
        if not is_hp(run, "run"):
            reject(run)
        for obj in elements(run):
            if is_hp(obj, "secPr"):
                continue
            if is_hp(obj, "ctrl") and all(is_hp(c, "colPr") for c in elements(obj)):
                continue
            if not is_hp(obj, "t") or elements(obj):
                reject(obj)


def numbered_para_ids(parts):
    """Paragraph properties that can insert heading text when rendered."""
    header = xml(parts["Contents/header.xml"])
    return {p.getAttribute("id") for p in header.getElementsByTagNameNS("*", "paraPr")
            if any(h.getAttribute("type") in {"NUMBER", "BULLET", "OUTLINE"}
                   for h in p.getElementsByTagNameNS("*", "heading"))}


def underline_styles(header):
    """Resolve explicit bottom-underline settings in the source header only.

    Unknown/missing/ambiguous definitions are not treated as no underline.
    """
    styles = {}
    for prop in header.getElementsByTagNameNS(HH, "charPr"):
        ident = prop.getAttribute("id")
        if not ident:
            continue
        under = [c for c in elements(prop)
                 if c.namespaceURI == HH and c.localName == "underline"]
        kind = under[0].getAttribute("type") if len(under) == 1 else ""
        value = {"BOTTOM": True, "NONE": False, "TOP": False}.get(kind)
        styles[ident] = None if ident in styles else value
    return styles


def underline_spans(p, styles):
    """Return confirmed bottom-underline and unknown half-open Unicode spans."""
    spans = {True: [], None: []}
    offset = 0
    for t in text_nodes(p):
        length = sum(len(n.data) for n in t.childNodes
                     if n.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE))
        end = offset + length
        state = styles.get(t.parentNode.getAttribute("charPrIDRef"))
        if length and state in spans:
            ranges = spans[state]
            if ranges and ranges[-1][1] == offset:
                ranges[-1] = (ranges[-1][0], end)
            else:
                ranges.append((offset, end))
        offset = end
    return spans[True], spans[None]


def has_uncovered(spans, covering):
    """Whether an ordered half-open range contains text outside covering."""
    j = 0
    for start, end in spans:
        while j < len(covering) and covering[j][1] <= start:
            j += 1
        if j == len(covering) or covering[j][0] > start or covering[j][1] < end:
            return True
    return False


def compare_underline_records(source_records, output_paragraphs, styles):
    """Report XML bottom-underline changes, not rendered appearance."""
    lost, added, unknown = [], [], []
    matched = 0
    for index, ((before, before_unknown), paragraph) in enumerate(
            zip(source_records, output_paragraphs), 1):
        after, after_unknown = underline_spans(paragraph, styles)
        if before_unknown or after_unknown:
            unknown.append(index)
            continue
        missing = has_uncovered(before, after)
        extra = has_uncovered(after, before)
        if missing:
            lost.append(index)
        if extra:
            added.append(index)
        if before and not missing and not extra:
            matched += 1

    def brief(label, positions):
        first = ", ".join(map(str, positions[:5]))
        return f"{label} {len(positions)}문단" + (f" (원본 {first}번)" if first else "")

    if not (lost or added or unknown or matched):
        return None
    return ("   ·   출력 XML 아래 밑줄 비교: " + ", ".join((
        f"위치 일치 {matched}문단", brief("누락", lost), brief("추가", added),
        brief("판독 불가", unknown))) +
        ". 누락·추가는 같은 문단에서 함께 발생할 수 있습니다. "
        "판독 불가는 비교하지 않았으며, 한글 렌더링 검사는 아닙니다.")


def get_lines(path, *, warnings=None, underline_records=None):
    mixed_run_paragraphs = 0
    mixed_run_positions = []
    underlined_count = unknown_count = 0
    underline_positions = []
    if path.suffix.lower() == ".txt":
        if path.stat().st_size > MAX_XML:
            raise FormatError("텍스트 파일은 8 MiB 이하여야 합니다.")
        try:
            s = load(path).decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise FormatError("UTF-8 텍스트를 읽을 수 없습니다. 원본은 그대로 두고 UTF-8로 다른 이름으로 저장한 뒤 다시 시도하세요.") from exc
        s = s.replace("\r\n", "\n").replace("\r", "\n")
        if re.search(r"[\x00-\x08\x0b-\x1f\ufffe\uffff]", s):
            raise FormatError("텍스트에 처리할 수 없는 문자가 있습니다.")
        rows = s.removesuffix("\n").split("\n")
    elif path.suffix.lower() == ".hwpx":
        parts = read_package(load(path))
        numbered = numbered_para_ids(parts)
        styles = underline_styles(xml(parts["Contents/header.xml"]))
        rows = []
        for name in sections(parts):
            for p in paragraphs(xml(parts[name])):
                validate_plain(p, len(rows) + 1)
                if p.getAttribute("paraPrIDRef") in numbered:
                    raise FormatError("자동 번호는 원문에서 일반 문자로 바꿔 주세요.")
                # Source character formatting is replaced by the template's first
                # visible run. Warn only when visibly non-empty text runs differ;
                # blank/control-only runs are not evidence of partial emphasis.
                run_styles = {t.parentNode.getAttribute("charPrIDRef")
                              for t in text_nodes(p)
                              if any(n.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE)
                                     and n.data.strip() for n in t.childNodes)}
                if len(run_styles) > 1:
                    mixed_run_paragraphs += 1
                    if len(mixed_run_positions) < 5:
                        mixed_run_positions.append(len(rows) + 1)
                if warnings is not None or underline_records is not None:
                    spans, unknown = underline_spans(p, styles)
                    if underline_records is not None:
                        underline_records.append((spans, unknown))
                    if spans:
                        underlined_count += 1
                        # Report at most five spans across the document.
                        for start, end in spans[:max(0, 5 - len(underline_positions))]:
                            underline_positions.append(f"{len(rows) + 1}문단 {start + 1}~{end}자")
                    if unknown:
                        unknown_count += 1
                rows.append(plain(p))
    else:
        raise FormatError("원본은 .hwpx 또는 UTF-8 .txt 파일이어야 합니다.")
    if not any(s.strip() for s in rows):
        raise FormatError("비어 있는 원본입니다.")
    if len(rows) > MAX_ROWS:
        raise FormatError("최대 20,000문단까지 처리합니다.")
    if mixed_run_paragraphs and warnings is not None:
        positions = ", ".join(map(str, mixed_run_positions))
        remaining = mixed_run_paragraphs - len(mixed_run_positions)
        if remaining:
            positions += f" (외 {remaining}개)"
        warnings.append(f"   ·   원본 글자 서식이 섞인 문단 {mixed_run_paragraphs}개: "
                        f"원본 문단 번호 {positions} (빈 문단 포함, 문서 순서). "
                        "부분 강조는 옮기지 않습니다. 한글에서 확인하세요.")
    if warnings is not None and underlined_count:
        warnings.append(f"   ·   원본 아래 밑줄이 확인된 문단 {underlined_count}개: "
                        f"처음 최대 5개 구간 {', '.join(underline_positions)} "
                        "(빈 문단 포함, 유니코드 문자 위치). 밑줄은 옮기지 않습니다.")
    if warnings is not None and unknown_count:
        warnings.append(f"   ·   원본 밑줄 설정을 판독할 수 없는 문단 {unknown_count}개: "
                        "누락·불명확한 글자 서식 참조. 밑줄이 없다는 뜻이 아닙니다.")
    return rows


def role(text):
    text = text.lstrip()
    # A spaced month/day is ambiguous without a weekday or date suffix.
    date = re.match(r"^([0-9]{1,2})\.\s*([0-9]{1,2})\.\s*(?:\([월화수목금토일]\)|부터|까지)", text)
    if date:
        month, day = map(int, date.groups())
        # No year is specified, so allow February 29.
        if 1 <= month <= 12 and 1 <= day <= (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)[month - 1]:
            return BODY
    if re.match(r"^(?:\d{1,3}(?:\.(?!\d)|\))|문제\s*\d+|\[\d+번\])", text):
        return "{{문항}}"
    if re.match(r"^[①-⑳]", text):
        return "{{선지}}"
    if re.match(r"^(?:\[(?:정답|해설)\]|(?:정답|해설)\s*[:：])", text):
        return "{{해설}}"
    return BODY


def new_paragraph(sample, line, uid):
    """Inherit paragraph settings and first visible run. Never clone section controls."""
    p = sample.cloneNode(False)
    p.setAttribute("id", str(uid))
    p.setAttribute("pageBreak", "0")
    p.setAttribute("columnBreak", "0")
    t = next(t for t in text_nodes(sample) if any(
        n.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE) and n.data.strip()
        for n in t.childNodes))
    run = t.parentNode.cloneNode(False)
    clean = t.cloneNode(False)
    clean.appendChild(sample.ownerDocument.createTextNode(line))
    run.appendChild(clean)
    p.appendChild(run)
    return p


def fill(parts, lines):
    locations = {}
    docs = {}
    for name in sections(parts):
        doc = docs[name] = xml(parts[name])
        for i, p in enumerate(paragraphs(doc)):
            token = plain(p).strip()
            if token not in MARKS:
                continue
            validate_plain(p, i + 1)
            if token in locations:
                raise FormatError(f"{token} 표식은 한 번만 넣어 주세요.")
            if token != BODY and (p.getElementsByTagNameNS(HP, "secPr")
                                  or p.getElementsByTagNameNS(HP, "ctrl")):
                raise FormatError("문서의 첫 구역 설정을 포함한 문단에는 본문 표식을 넣어 주세요.")
            locations[token] = name, p
    if BODY not in locations:
        raise FormatError("양식의 독립된 본문 문단에 {{본문}}을 한 번 입력해 주세요.")
    name, anchor = locations[BODY]
    if any(key != name for key, _ in locations.values()):
        raise FormatError("문단 표식은 같은 구역에 모아 주세요.")
    # Only selected markers can add automatic numbering to inserted paragraphs.
    # A text comparison does not see numbers or bullets generated during display.
    numbered = numbered_para_ids(parts)
    classified = list(map(role, lines))
    applied = [token if token in locations else BODY for token in classified]
    selected = set(applied)
    for token in MARKS:
        if token in selected and locations[token][1].getAttribute("paraPrIDRef") in numbered:
            raise FormatError(f"양식의 {token} 표식에 자동 번호·글머리표·개요 번호가 설정되어 있습니다. "
                              "표식 문단의 자동 번호를 해제한 뒤 다시 시도하세요.")
    doc = docs[name]
    in_use = {p.getAttribute("id") for d in docs.values() for p in d.getElementsByTagNameNS(HP, "p")}
    uid = 1
    order = paragraphs(doc)
    samples = {p for _, p in locations.values()}
    offset = sum(p not in samples for p in order[:order.index(anchor)])
    original = [plain(p) for p in order if p not in samples]
    root = anchor.parentNode
    for i, (line, token) in enumerate(zip(lines, applied)):
        while str(uid) in in_use:
            uid += 1
        sample = locations[token][1]
        out = new_paragraph(sample, line, uid)
        uid += 1
        if i == 0:
            out.setAttribute("id", anchor.getAttribute("id") or out.getAttribute("id"))
            for attr in ("pageBreak", "columnBreak"):
                out.setAttribute(attr, anchor.getAttribute(attr) or "0")
            # A marker may be the first paragraph, which owns the page and column setup.
            for old in elements(anchor):
                if is_hp(old, "run"):
                    control_run = old.cloneNode(False)
                    for c in elements(old):
                        if is_hp(c, "secPr") or is_hp(c, "ctrl"):
                            control_run.appendChild(c.cloneNode(True))
                    if elements(control_run):
                        out.insertBefore(control_run, out.lastChild)
        root.insertBefore(out, anchor)
    for _, p in locations.values():
        root.removeChild(p)
    for p in paragraphs(doc):
        for c in elements(p):
            if is_hp(c, "linesegarray"):
                p.removeChild(c)
    parts[name] = doc.toxml(encoding="UTF-8", standalone=True)
    expected = original[:offset] + lines + original[offset:]
    if "Preview/PrvText.txt" in parts:
        preview = "\r\n".join(plain(p) for d in docs.values() for p in paragraphs(d))
        parts["Preview/PrvText.txt"] = preview[:2048].encode("utf-8")
    # An optional thumbnail would otherwise still show the original template.
    if not any(b"PrvImage.png" in data for key, data in parts.items()
               if key.endswith((".xml", ".hpf", ".rdf"))):
        parts.pop("Preview/PrvImage.png", None)
    counts = Counter(applied)
    fallback = Counter(token for token, actual in zip(classified, applied)
                       if token != actual)
    summary = "   ·   적용 서식: " + ", ".join(
        f"{token[2:-2]} {counts[token]}문단" for token in MARKS)
    if fallback:
        summary += "   ·   표식 없음 → 본문 대체: " + ", ".join(
            f"{token[2:-2]} {fallback[token]}문단" for token in MARKS if fallback[token])
    return name, expected, summary, offset


PREVIEW_IMAGE_WARNING = "   ·   양식 미리보기 그림이 남아 있습니다. 공유 전에 확인하세요."


def build_result(template, source, *, warnings=None):
    """Run conversion and text verification in memory without writing a file."""
    template, source = map(Path, (template, source))
    if template.suffix.lower() != ".hwpx":
        raise FormatError("양식 파일에는 .hwpx 확장자가 필요합니다.")
    # Compare file identity, not spelling: the same file may have another path.
    if template.samefile(source):
        raise FormatError("양식 파일이 원본에도 선택되었습니다. 양식을 제외하고 원본만 선택해 주세요.")
    source_warnings = []
    underline_records = [] if warnings is not None and source.suffix.lower() == ".hwpx" else None
    lines = get_lines(source, warnings=source_warnings, underline_records=underline_records)
    parts = read_package(load(template))
    name, expected, style_summary, offset = fill(parts, lines)
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as z:
        z.writestr("mimetype", parts["mimetype"], compress_type=ZIP_STORED)
        for key, data in parts.items():
            if key != "mimetype":
                z.writestr(key, data)
    result = buffer.getvalue()
    verified = read_package(result)
    output_paragraphs = paragraphs(xml(verified[name]))
    if [plain(p) for p in output_paragraphs] != expected:
        raise FormatError("변환 전후의 문단 내용이나 순서가 다릅니다. 저장을 중단했습니다.")
    if warnings is not None:
        warnings.append(style_summary)
        warnings.extend(source_warnings)
        if underline_records is not None:
            summary = compare_underline_records(
                underline_records, output_paragraphs[offset:offset + len(lines)],
                underline_styles(xml(verified["Contents/header.xml"])))
            if summary:
                warnings.append(summary)
        if "Preview/PrvImage.png" in verified:
            warnings.append(PREVIEW_IMAGE_WARNING)
    return result, len(lines)


def convert(template, source, destination, *, warnings=None):
    destination = Path(destination)
    if destination.suffix.lower() != ".hwpx":
        raise FormatError("결과 파일에는 .hwpx 확장자가 필요합니다.")
    if destination.exists():
        raise FileExistsError(f"기존 파일을 덮어쓰지 않습니다. 새 이름을 선택하세요. {destination.name}")
    result, count = build_result(template, source, warnings=warnings)
    # Exclusive creation stays outside the cleanup block: an existing file
    # must never be removed if opening the target fails.
    f = destination.open("xb")
    created = None
    try:
        with f:
            created = os.fstat(f.fileno())
            if f.write(result) != len(result):
                raise OSError("결과 파일을 끝까지 기록하지 못했습니다.")
            f.flush()
    except BaseException:
        # A flush, close, or Ctrl+C can leave a partial ZIP. Remove only the
        # file this call created, not a replacement installed at the path.
        try:
            if created is not None and os.path.samestat(created, destination.lstat()):
                destination.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise OSError(f"저장에 실패했고 불완전한 결과 파일도 지우지 못했습니다. 확인해 주세요. {destination.name}") from exc
        raise
    return count


def output_name(source):
    return source.stem + "_refit.hwpx"


def input_path_key(path):
    # Resolve existing parent-directory aliases, including missing input files.
    try:
        return str(path.resolve()).casefold()
    except (OSError, RuntimeError):
        return str(path.absolute()).casefold()


def batch(template, sources, output_dir):
    sources = list(sources)
    input_paths = {input_path_key(source) for source in sources}
    for source in sources:
        target = output_dir / output_name(source)
        try:
            if input_path_key(target) in input_paths:
                raise FormatError(f"저장 이름이 선택한 원본 경로와 겹칩니다. 다른 결과 폴더를 선택하세요. {target.name}")
            warnings = []
            count = convert(template, source, target, warnings=warnings)
            yield True, f"{target.name}   ·   {count}문단 대조 완료" + "".join(warnings)
        except (OSError, ValueError, RecursionError, OverflowError) as exc:
            yield False, f"{source.name}   ·   {exc}"


def output_name_counts(sources):
    # Warn about names that can collide on case-insensitive filesystems, too.
    return Counter(output_name(source).casefold() for source in sources)


def check_batch(template, sources, output_dir=None):
    sources = list(sources)
    names = output_name_counts(sources)
    input_paths = {input_path_key(source) for source in sources} if output_dir is not None else set()
    for source in sources:
        try:
            warnings = []
            _, count = build_result(template, source, warnings=warnings)
            name = output_name(source)
            warning = (f"   ·   저장 이름 충돌 가능: {name} (같은 이름의 원본을 나누어 저장하세요)"
                       if names[name.casefold()] > 1 else "")
            if output_dir is not None:
                target = Path(output_dir) / name
                if input_path_key(target) in input_paths:
                    warning += f"   ·   저장 이름이 선택한 원본 경로와 겹칩니다: {name}"
                if target.exists() or target.is_symlink():
                    warning += f"   ·   저장 경로에 이미 존재: {name} (기존 항목은 변경되지 않습니다)"
            yield True, f"{source.name}   ·   {count}문단 대조 완료 (저장 안 함){warning}" + "".join(warnings)
        except (OSError, ValueError, RecursionError, OverflowError) as exc:
            yield False, f"{source.name}   ·   {exc}"


def examples_dir():
    """The editable examples travel beside the source file or portable EXE."""
    launcher = sys.executable if getattr(sys, "frozen", False) else __file__
    return Path(launcher).resolve().parent / "examples"


def window(*, self_test=False):
    import tkinter as tk
    from tkinter import filedialog, ttk

    root = tk.Tk()
    root.title("HWPX Refit 0.1.0   /   한글 양식 변환")
    root.geometry("720x560")
    root.minsize(590, 460)
    box = ttk.Frame(root, padding=24)
    box.pack(fill="both", expand=True)
    box.columnconfigure(1, weight=1)
    box.rowconfigure(8, weight=1)
    ttk.Label(box, text="내 양식으로 옮기기", font=("Malgun Gothic", 18, "bold")).grid(
        row=0, column=0, sticky="w")
    ttk.Label(box, text="양식에서 내용을 넣을 자리에 {{본문}}을 한 문단으로 넣어 주세요.\n"
              "원본은 일반 문단만 지원해요. 검사는 문단 내용·순서만 확인해요.\n"
              "익명화나 한글에서 열기·인쇄 모양은 검사하지 않아요.",
              justify="left").grid(row=1, columnspan=2, sticky="w", pady=(10, 20))
    choice = [None, (), None]
    labels = [tk.StringVar(value=v) for v in ("HWPX 양식 한 개", "HWPX 또는 UTF-8 TXT 여러 개", "새 파일을 저장할 폴더")]
    status = tk.StringVar(value="모든 작업은 이 컴퓨터에서 진행해요.")
    log = tk.Text(box, height=8, wrap="word", padx=10, pady=10, state="disabled")

    def choose(i):
        if i == 0:
            value = filedialog.askopenfilename(filetypes=[("한글 양식", "*.hwpx")])
        elif i == 1:
            value = filedialog.askopenfilenames(filetypes=[("원본 문서", "*.hwpx *.txt")])
        else:
            value = filedialog.askdirectory()
        if value:
            choice[i] = value
            labels[i].set(f"{len(value)}개  ·  {Path(value[0]).name}" if i == 1 else
                          (Path(value).name or value))
            update_actions()

    def update_actions():
        ready = bool(choice[0] and choice[1])
        check.config(state="normal" if ready else "disabled")
        action.config(state="normal" if ready and choice[2] else "disabled")

    def run(save):
        check.config(state="disabled")
        action.config(state="disabled")
        log.config(state="normal")
        log.delete("1.0", "end")
        done = 0
        total = len(choice[1])
        status.set("원본 문단을 옮기고 대조하고 있어요.")
        root.update_idletasks()
        try:
            template = Path(choice[0])
            sources = [Path(value) for value in choice[1]]
            results = batch(template, sources, Path(choice[2])) if save else check_batch(template, sources, choice[2])
            for ok, msg in results:
                log.insert("end", ("완료   " if ok else "확인   ") + msg + "\n")
                done += ok
                root.update_idletasks()
            if save:
                hint = "한글에서 쪽 나눔과 서식을 확인하세요." if done == total else "아래 사유를 확인해 주세요."
                status.set(f"{total}개 중 {done}개 저장   ·   {hint}")
            else:
                collisions = sum(count > 1 for count in output_name_counts(sources).values())
                warning = f"   ·   저장 이름 충돌 가능 {collisions}건" if collisions else ""
                status.set(f"문단 대조 {done}/{total}개 통과{warning}   ·   저장 안 함")
        finally:
            log.config(state="disabled")
            update_actions()

    for i, name in enumerate(("1   양식 선택", "2   원본 선택", "3   결과 폴더 (저장용)")):
        ttk.Button(box, text=name, command=lambda i=i: choose(i), width=18).grid(
            row=i+2, column=0, sticky="ew", pady=6, ipady=4)
        ttk.Label(box, textvariable=labels[i], wraplength=380).grid(row=i+2, column=1, sticky="w", padx=14)
    check = ttk.Button(box, text="저장 없이 먼저 검사", command=lambda: run(False), state="disabled")
    check.grid(row=5, columnspan=2, sticky="ew", pady=(12, 4), ipady=5)
    action = ttk.Button(box, text="변환하고 문단 대조하기", command=lambda: run(True), state="disabled")
    action.grid(row=6, columnspan=2, sticky="ew", pady=(4, 10), ipady=5)
    ttk.Label(box, textvariable=status).grid(row=7, columnspan=2, sticky="w", pady=(0, 8))
    log.grid(row=8, columnspan=2, sticky="nsew")

    def try_sample():
        folder = examples_dir()
        sample_template, sample_text = folder / "lesson.hwpx", folder / "reading.txt"
        if not (sample_template.is_file() and sample_text.is_file()):
            status.set("예제 파일을 찾지 못했어요. 압축을 모두 풀고 examples 폴더를 확인하세요.")
            return
        # A demo must never inherit a folder previously chosen for real documents.
        choice[:] = [str(sample_template), (str(sample_text),), None]
        for label, value in zip(labels, ("lesson.hwpx  ·  예제 양식", "reading.txt  ·  예제 원고", "새 파일을 저장할 폴더")):
            label.set(value)
        run(False)

    demo = ttk.Button(box, text="예제로 먼저 해 보기", command=try_sample)
    demo.grid(row=0, column=1, sticky="e")
    if self_test:
        import tempfile
        root.withdraw()
        try:
            demo.invoke()
            if "9문단 대조 완료" not in log.get("1.0", "end"):
                raise RuntimeError("The packaged sample check did not pass.")
            with tempfile.TemporaryDirectory() as tmp:
                choice[2] = tmp
                update_actions()
                action.invoke()
                rows = get_lines(Path(tmp) / "reading_refit.hwpx")
                if rows[1:] != get_lines(examples_dir() / "reading.txt"):
                    raise RuntimeError("The sample output changed the text.")
        finally:
            root.destroy()
        return
    root.mainloop()


def main():
    if sys.argv[1:] == ["--self-test"]:
        window(self_test=True)
        return 0
    if len(sys.argv) == 1 or getattr(sys, "frozen", False):
        window()
        return 0
    parser = argparse.ArgumentParser(description="한글 양식에 원문 문단을 순서대로 옮깁니다.")
    parser.add_argument("--template", type=Path, required=True, help="표식이 있는 .hwpx 파일")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="결과를 저장할 기존 폴더")
    mode.add_argument("--check", action="store_true", help="파일을 저장하지 않고 변환 가능 여부와 문단 대조를 확인")
    parser.add_argument("--check-folder", type=Path, help="--check에서 결과 이름이 이미 있는지 확인할 기존 폴더")
    parser.add_argument("sources", nargs="+", type=Path, help=".hwpx 또는 UTF-8 .txt")
    args = parser.parse_args()
    if args.out is not None and not args.out.is_dir():
        parser.error("--out은 기존 폴더여야 합니다.")
    if args.check_folder is not None and (not args.check or not args.check_folder.is_dir()):
        parser.error("--check-folder는 --check와 함께 사용하며 기존 폴더여야 합니다.")
    failed = False
    results = (check_batch(args.template, args.sources, args.check_folder) if args.check
               else batch(args.template, args.sources, args.out))
    for ok, message in results:
        print(("OK" if ok else "ERROR"), message)
        failed |= not ok
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
