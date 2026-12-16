"""Unified note import parsers.

Every source is normalized to notes, attachments and visible warnings.  This
module never writes the database or filesystem, so preview and apply use the
same parser and cannot disagree about what will be imported.
"""
from __future__ import annotations

import base64
import csv
import datetime as dt
import hashlib
import io
import json
import mimetypes
import re
import zipfile
from html import unescape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

import yaml


MAX_ARCHIVE_MEMBERS = 10_000
MAX_ARCHIVE_UNCOMPRESSED = 500 * 1024 * 1024
MAX_NOTE_CHARS = 5_000_000
# 审计 R5-F3：zip 头的 file_size 是中央目录里可任意伪造的声明值，所有体量闸门都必须
# 以「实际解压出的字节数」为准；单成员上限与单附件上限（main.ATTACH_MAX_BYTES）取同级。
IMPORT_MEMBER_MAX_BYTES = 10 * 1024 * 1024
# 审计 R6-P2：跨成员「实际解压」累计闸。单成员 10MB 闸挡不住「一万个成员各几 MB」——
# 声明总量闸（MAX_ARCHIVE_UNCOMPRESSED）按可伪造的 zip 头求和，拦不住；笔记类成员
# 解码后全部驻留内存，不设累计闸可把进程放大数十 GB（OOM 单进程全灭）。笔记类按
# 驻留预算从紧（64MB），附件类流式落盘不驻留、只限 CPU/IO（512MB）。超限整包拒绝。
IMPORT_NOTE_BYTES_TOTAL = 64 * 1024 * 1024
IMPORT_ASSET_BYTES_TOTAL = 512 * 1024 * 1024
_NOTE_MEMBER_EXTS = (".md", ".markdown", ".txt", ".html", ".htm", ".csv", ".docx", ".pdf", ".enex")
# R7 审计 D7-010：非 zip 单文件（docx/pdf/enex）解析器按字节接口，必须整读进内存——
# zip 已走 spool 流式驻盘，这条路径是最后的无驻留闸入口。双并发（IMPORT_WORKERS=2）
# 各自 文件+解析放大 的驻留按 50MB 闸封顶（≈300MB 瞬时，容器 768m 内安全）。
IMPORT_FILE_RESIDENT_MAX = 50 * 1024 * 1024
# 2026-11 安全专项自查 #3：「小文件放大」闸——三个解析器此前都存在「几百字节的输入让进程
# 吃掉数 GB / 数秒到上千秒」的路径，各自封顶（数值见各使用处注释）。
FRONTMATTER_MAX_CHARS = 64 * 1024        # Markdown 属性区上限（正常只有几十到几千字符）
FRONTMATTER_MAX_DEPTH = 16               # 属性区嵌套深度上限
IMPORT_DOCX_TOTAL_MAX_BYTES = 64 * 1024 * 1024  # DOCX 内层成员解压总量（单成员仍受 10MB 闸）
PDF_MAX_PAGES = 2000                     # 超过直接拒绝（请拆分后再导）
PDF_SCAN_MAX_PAGES = 200                 # 最多把多少个无文字层的扫描页转成图片
PDF_MAX_SIDE_PX = 2400                   # 单页渲染最长边像素（A4 按 1.5 倍约 1263×1786，不受影响）
PDF_RENDER_BUDGET_BYTES = 64 * 1024 * 1024  # 全文扫描图 PNG 总量预算


def _read_member_capped(zf: zipfile.ZipFile, info, limit: int = IMPORT_MEMBER_MAX_BYTES) -> bytes:
    """按块解压并计数，真实字节超限立刻抛错——绝不先 zf.read 整读再判。"""
    got = bytearray()
    with zf.open(info) as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            got += chunk
            if len(got) > limit:
                raise ImportFormatError(
                    f"压缩包成员实际解压超过 {limit // (1024 * 1024)}MB 上限（声明体积不可信）")
    return bytes(got)
SAFE_ASSET_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".pdf", ".txt",
    ".md", ".csv", ".docx", ".xlsx", ".pptx", ".zip", ".enex", ".json",
    ".mp3", ".m4a", ".wav", ".mp4", ".mov",
}


class ImportFormatError(ValueError):
    pass


def _clean_name(value: str, fallback: str = "未命名") -> str:
    # 安全专项自查 #3：容器类型（属性区把标题写成列表/字典）不逐层展开成文字——直接用兜底名
    if isinstance(value, (list, dict, tuple, set)):
        value = fallback
    value = re.sub(r"[\\/:*?\"<>|\r\n\t]", "_", str(value or "").strip())
    return value[:120] or fallback


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def _parse_time(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (list, dict, tuple, set)):
        return None  # 安全专项自查 #3：不对容器做 str()（别名炸弹的放大点之一）
    if isinstance(value, (int, float)):
        value = float(value)
        return int(value if value > 10_000_000_000 else value * 1000)
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{8}T\d{6}Z", text):
            return int(dt.datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
        return int(dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() * 1000)
    except (ValueError, OverflowError):
        return None


class _FrontmatterLoader(yaml.SafeLoader):
    """Markdown 属性区专用加载器：拒绝别名（&锚点 / *别名）并限制嵌套深度。
    安全专项自查 #3：YAML 别名可以让几百字节的属性区表示指数级嵌套的结构，后续 str()
    展开就是「307 字节 0.01 秒、407 字节 0.99 秒、每加 50 字节慢 10 倍」的炸弹；
    正常笔记的属性区（tags/aliases/日期）从不使用别名，整块拒绝无损。"""

    _depth = 0

    def compose_node(self, parent, index):
        if self.check_event(yaml.events.AliasEvent):
            raise yaml.YAMLError("属性区使用了别名，已整块忽略")
        self._depth += 1
        if self._depth > FRONTMATTER_MAX_DEPTH:
            raise yaml.YAMLError("属性区嵌套过深，已整块忽略")
        try:
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1


def _frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    match = re.match(r"^---[ \t]*\r?\n([\s\S]*?)\n---[ \t]*(?:\r?\n|$)", text)
    if not match:
        return {}, text
    body = text[match.end():]
    raw = match.group(1)
    if len(raw) > FRONTMATTER_MAX_CHARS:
        return {}, body  # 超大属性区按「没有属性」处理：正文照常导入，只是不带标签/日期
    try:
        meta = yaml.load(raw, Loader=_FrontmatterLoader) or {}
        if not isinstance(meta, dict):
            meta = {}
    except (yaml.YAMLError, RecursionError, ValueError):
        meta = {}
    return meta, body


def _tags(meta: dict) -> list[str]:
    raw = meta.get("tags") or meta.get("tag") or []
    if isinstance(raw, str):
        raw = re.split(r"[,，\s]+", raw.lstrip("#"))
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        # 安全专项自查 #3：凑够上限就停——原先「不在结果里才追加」对上万个互不相同的标签
        # 是平方级比较；容器项同样不展开
        if len(out) >= 100:
            break
        if isinstance(item, (list, dict, tuple, set)):
            continue
        tag = str(item).strip().lstrip("#")
        if tag and tag not in out:
            out.append(tag[:60])
    return out[:100]


def _note(title: str, content: str, notebook: str = "导入", tags=None,
          created_at=None, updated_at=None, deleted=False, source_path="") -> dict:
    return {
        "title": _clean_name(title, "无标题笔记"),
        "content": str(content or "")[:MAX_NOTE_CHARS].strip(),
        "notebook": _clean_name(notebook, "导入"),
        "tags": list(tags or []),
        "created_at": _parse_time(created_at),
        "updated_at": _parse_time(updated_at),
        "deleted": bool(deleted),
        "source_path": str(source_path or ""),
    }


def _asset(key: str, filename: str, data: bytes, mime: str = "") -> dict:
    ext = Path(filename).suffix.lower()
    return {
        "key": str(key),
        "filename": _clean_name(Path(filename).name, "附件" + ext),
        "data": bytes(data),
        # 审计 R5-F3 记账收口：size 恒取实际字节数（与附件族一致），
        # 压缩包成员那条路径同理不得信 zip 头的声明值。
        "size": len(data or b""),
        "mime": mime or mimetypes.guess_type(filename)[0] or "application/octet-stream",
        "ext": ext,
    }


class _MarkdownHTMLParser(HTMLParser):
    """Small, dependency-free HTML/ENML to readable Markdown converter."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.links: list[str] = []
        self.skip = 0
        self.list_depth = 0
        self.in_pre = False
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attrs = dict(attrs)
        if tag in ("script", "style", "noscript"):
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "title":
            self._in_title = True
        elif tag in ("p", "div", "section", "article", "header", "footer"):
            self.out.append("\n\n")
        elif re.fullmatch(r"h[1-6]", tag):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "br":
            self.out.append("  \n")
        elif tag in ("strong", "b"):
            self.out.append("**")
        elif tag in ("em", "i"):
            self.out.append("*")
        elif tag in ("s", "strike", "del"):
            self.out.append("~~")
        elif tag == "code" and not self.in_pre:
            self.out.append("`")
        elif tag == "pre":
            self.in_pre = True
            self.out.append("\n\n```\n")
        elif tag == "blockquote":
            self.out.append("\n\n> ")
        elif tag in ("ul", "ol"):
            self.list_depth += 1
            self.out.append("\n")
        elif tag == "li":
            self.out.append("\n" + "  " * max(0, self.list_depth - 1) + "- ")
        elif tag == "a":
            self.out.append("[")
            self.links.append(attrs.get("href", ""))
        elif tag == "img":
            src = attrs.get("src", "")
            alt = attrs.get("alt", "图片")
            if src:
                self.out.append(f"![{alt}]({src})")
        elif tag == "en-media":
            key = attrs.get("hash", "")
            if key:
                self.out.append(f"![Evernote 附件](jianji-asset://enex:{key})")
        elif tag == "tr":
            self.out.append("\n| ")
        elif tag in ("td", "th"):
            if not self.out or not self.out[-1].endswith(("| ", "|")):
                self.out.append(" | ")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style", "noscript"):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag == "title":
            self._in_title = False
        elif tag in ("strong", "b"):
            self.out.append("**")
        elif tag in ("em", "i"):
            self.out.append("*")
        elif tag in ("s", "strike", "del"):
            self.out.append("~~")
        elif tag == "code" and not self.in_pre:
            self.out.append("`")
        elif tag == "pre":
            self.out.append("\n```\n")
            self.in_pre = False
        elif tag in ("ul", "ol"):
            self.list_depth = max(0, self.list_depth - 1)
            self.out.append("\n")
        elif tag == "a":
            href = self.links.pop() if self.links else ""
            self.out.append(f"]({href})")
        elif tag == "tr":
            self.out.append(" |")
        elif tag in ("p", "div", "section", "article", "blockquote") or re.fullmatch(r"h[1-6]", tag):
            self.out.append("\n")

    def handle_data(self, data):
        if self.skip:
            return
        if self._in_title:
            self.title += data
        elif self.in_pre:
            self.out.append(data)
        else:
            self.out.append(re.sub(r"[ \t\r\f\v]+", " ", data))

    def markdown(self) -> str:
        text = unescape("".join(self.out))
        text = re.sub(r"\n[ \t]+\n", "\n\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


def _html_to_markdown(text: str) -> tuple[str, str]:
    parser = _MarkdownHTMLParser()
    parser.feed(text)
    return parser.title.strip(), parser.markdown()


def _markdown_file(data: bytes, filename: str, notebook: str, source_path: str, *, native=False) -> dict:
    text = _decode_text(data)
    meta, body = _frontmatter(text)
    title = meta.get("title")
    # 安全专项自查 #3：标题写成列表/字典（或空）时用文件名，不去展开容器
    if isinstance(title, (list, dict, tuple, set)) or not str(title or "").strip():
        title = Path(filename).stem
    nb = meta.get("notebook") or notebook
    note = _note(title, body, nb, _tags(meta), meta.get("created") or meta.get("date"),
                 meta.get("updated") or meta.get("modified"), bool(meta.get("deleted")), source_path)
    if native and "note_id" in meta:
        # 导出时在属性区后额外写一个空行。只去掉这一行，保留原文的缩进和末尾换行。
        note["content"] = body.removeprefix("\n")[:MAX_NOTE_CHARS]
    return note


def _html_file(data: bytes, filename: str, notebook: str, source_path: str) -> dict:
    title, body = _html_to_markdown(_decode_text(data))
    return _note(title or Path(filename).stem, body, notebook, source_path=source_path)


def _csv_file(data: bytes, filename: str, notebook: str, source_path: str) -> dict:
    rows = list(csv.reader(io.StringIO(_decode_text(data))))
    if not rows:
        body = ""
    else:
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        esc = lambda v: str(v).replace("|", "\\|").replace("\n", "<br>")
        body = "| " + " | ".join(map(esc, rows[0])) + " |\n"
        body += "| " + " | ".join(["---"] * width) + " |\n"
        body += "\n".join("| " + " | ".join(map(esc, r)) + " |" for r in rows[1:])
    return _note(Path(filename).stem, body, notebook, source_path=source_path)


def _docx_member(zf: zipfile.ZipFile, name: str, spent: list, label: str) -> bytes:
    """DOCX 内层成员按**实际解压字节**设闸（安全专项自查 #3）：DOCX 本身是个 zip，
    此前 document.xml / 关系表 / 元数据都是 zf.read 整读——204KB 的 docx 里塞一个 200MB 的
    document.xml 照常载入。单成员沿用 10MB 闸，全文内层另有总量闸。成员不存在抛 KeyError
    （调用方按「缺少该部件」处理）；超限抛 ImportFormatError。"""
    info = zf.getinfo(name)
    try:
        raw = _read_member_capped(zf, info)
    except ImportFormatError as exc:
        raise ImportFormatError(f"Word 文档的{label}解压后超过单成员上限，无法解析") from exc
    if spent[0] + len(raw) > IMPORT_DOCX_TOTAL_MAX_BYTES:
        raise ImportFormatError("Word 文档内部内容解压后总量超过 64MB 上限，无法解析")
    spent[0] += len(raw)
    return raw


def _docx_media(zf: zipfile.ZipFile, arc: str, spent: list) -> bytes | None:
    """DOCX 内嵌图片：超单成员上限或总量闸时返回 None（调用方记一条提示后跳过这张图，
    正文照常导入——图片不是解析这个文档所必需的）。"""
    info = zf.getinfo(arc)
    try:
        raw = _read_member_capped(zf, info)
    except ImportFormatError:
        return None
    if spent[0] + len(raw) > IMPORT_DOCX_TOTAL_MAX_BYTES:
        return None
    spent[0] += len(raw)
    return raw


def _docx_file(data: bytes, filename: str, notebook: str, source_path: str) -> tuple[dict, list[dict], list[dict]]:
    warnings = []
    assets = []
    spent = [0]  # 内层成员实际解压累计（字节）
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ImportFormatError("DOCX 文件已损坏或格式不正确") from exc
    with zf:
        try:
            root = ET.fromstring(_docx_member(zf, "word/document.xml", spent, "正文"))
        except ImportFormatError:
            raise
        except (KeyError, ET.ParseError) as exc:
            raise ImportFormatError("DOCX 缺少 document.xml") from exc
        ns = {
            "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
            "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
            "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
        }
        rels = {}
        try:
            relroot = ET.fromstring(_docx_member(zf, "word/_rels/document.xml.rels", spent, "关系表"))
            for rel in relroot:
                rels[rel.attrib.get("Id", "")] = rel.attrib.get("Target", "")
        except (ImportFormatError, KeyError, ET.ParseError):
            pass  # 关系表不是解析正文所必需：缺失或异常时只是内嵌图片解析不出来
        asset_by_target = {}
        skipped_media = 0
        for target in sorted(set(rels.values())):
            if not target.startswith("media/"):
                continue
            arc = "word/" + target
            try:
                raw = _docx_media(zf, arc, spent)
            except KeyError:
                continue
            if raw is None:
                skipped_media += 1
                continue
            key = "docx:" + target
            asset_by_target[target] = key
            assets.append(_asset(key, Path(target).name, raw))
        if skipped_media:
            warnings.append({"code": "docx_media_skipped", "path": source_path,
                             "message": f"{skipped_media} 张内嵌图片过大（单张超过 10MB 或合计超过 64MB），未导入；正文不受影响"})

        def paragraph_md(p):
            texts = []
            for node in p.iter():
                if node.tag.endswith("}t") and node.text:
                    texts.append(node.text)
                elif node.tag.endswith("}tab"):
                    texts.append("\t")
                elif node.tag.endswith("}br"):
                    texts.append("  \n")
                elif node.tag.endswith("}blip"):
                    rid = node.attrib.get("{" + ns["r"] + "}embed", "")
                    target = rels.get(rid, "")
                    key = asset_by_target.get(target)
                    if key:
                        texts.append(f"\n![{Path(target).name}](jianji-asset://{key})\n")
            text = "".join(texts).strip()
            style = p.find("./w:pPr/w:pStyle", ns)
            style_val = style.attrib.get("{" + ns["w"] + "}val", "") if style is not None else ""
            hm = re.search(r"(?:Heading|标题)\s*([1-6])", style_val, re.I)
            if hm and text:
                return "#" * int(hm.group(1)) + " " + text
            if p.find("./w:pPr/w:numPr", ns) is not None and text:
                return "- " + text
            return text

        blocks = []
        body = root.find("w:body", ns)
        for child in list(body) if body is not None else []:
            if child.tag.endswith("}p"):
                value = paragraph_md(child)
                if value:
                    blocks.append(value)
            elif child.tag.endswith("}tbl"):
                rows = []
                for tr in child.findall(".//w:tr", ns):
                    row = []
                    for tc in tr.findall("w:tc", ns):
                        cell = " ".join(filter(None, (paragraph_md(p) for p in tc.findall(".//w:p", ns))))
                        row.append(cell.replace("|", "\\|"))
                    rows.append(row)
                if rows:
                    width = max(len(r) for r in rows)
                    rows = [r + [""] * (width - len(r)) for r in rows]
                    blocks.append("| " + " | ".join(rows[0]) + " |\n| " + " | ".join(["---"] * width) + " |\n" +
                                  "\n".join("| " + " | ".join(r) + " |" for r in rows[1:]))
        title = Path(filename).stem
        created = updated = None
        try:
            core = ET.fromstring(_docx_member(zf, "docProps/core.xml", spent, "文档属性"))
            for el in core:
                local = el.tag.rsplit("}", 1)[-1]
                if local == "title" and (el.text or "").strip():
                    title = el.text.strip()
                elif local == "created":
                    created = el.text
                elif local == "modified":
                    updated = el.text
        except (ImportFormatError, KeyError, ET.ParseError):
            pass  # 文档属性（标题/时间）缺失或异常时用文件名兜底
    source_key = "source:" + hashlib.sha256(data).hexdigest()
    assets.append(_asset(source_key, filename, data,
                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))
    blocks.append(f"[保留的原始 Word 文件](jianji-asset://{source_key})")
    return _note(title, "\n\n".join(blocks), notebook, created_at=created, updated_at=updated,
                 source_path=source_path), assets, warnings


def _pdf_file(data: bytes, filename: str, notebook: str, source_path: str) -> tuple[dict, list[dict], list[dict]]:
    try:
        import pymupdf as fitz  # pinned in requirements.txt
    except ImportError as exc:
        raise ImportFormatError("服务器缺少 PDF 解析组件 PyMuPDF") from exc
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ImportFormatError("PDF 文件已损坏、加密或格式不受支持") from exc
    title = str((doc.metadata or {}).get("title") or "").strip() or Path(filename).stem
    created = (doc.metadata or {}).get("creationDate")
    updated = (doc.metadata or {}).get("modDate")
    sections = []
    assets = []
    scanned = 0
    skipped = 0   # 因上限而未转成图片的扫描页
    failed = 0    # 渲染失败的扫描页
    rendered_bytes = 0
    # 安全专项自查 #3：扫描页转图片要过四道闸——总页数、扫描页数、单页最长边像素、全文图片总量。
    # 此前没有任何限制：416 字节的 PDF 声明一个 7200pt 的空白页，按 1.5 倍渲染就是 1.08 亿像素；
    # 一份小体积 PDF 也可以有成千上万个空白页。正常文档（A4 按 1.5 倍约 1263×1786）不受影响。
    if doc.page_count > PDF_MAX_PAGES:
        doc.close()
        raise ImportFormatError(f"PDF 超过 {PDF_MAX_PAGES} 页，请拆分成多个文件后再导入")
    try:
        for index, page in enumerate(doc):
            text = page.get_text("text").strip()
            if text:
                sections.append(f"## 第 {index + 1} 页\n\n{text}")
                continue
            scanned += 1
            if scanned > PDF_SCAN_MAX_PAGES or rendered_bytes >= PDF_RENDER_BUDGET_BYTES:
                skipped += 1
                sections.append(f"## 第 {index + 1} 页（扫描页）\n\n（未转成图片：扫描页过多或图片总量超过上限）")
                continue
            try:
                rect = page.rect
                side = max(abs(float(rect.width)), abs(float(rect.height)))
                zoom = min(1.5, PDF_MAX_SIDE_PX / side) if side > 0 else 1.5
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                png = pix.tobytes("png")
            except Exception:
                failed += 1
                sections.append(f"## 第 {index + 1} 页（扫描页）\n\n（未转成图片：该页无法渲染）")
                continue
            rendered_bytes += len(png)
            key = f"pdfscan:{hashlib.sha256(data).hexdigest()}:{index + 1}"
            name = f"{Path(filename).stem}-第{index + 1}页.png"
            assets.append(_asset(key, name, png, "image/png"))
            sections.append(f"## 第 {index + 1} 页（扫描页）\n\n![{name}](jianji-asset://{key})")
    finally:
        doc.close()
    source_key = "source:" + hashlib.sha256(data).hexdigest()
    assets.append(_asset(source_key, filename, data, "application/pdf"))
    sections.append(f"[保留的原始 PDF](jianji-asset://{source_key})")
    warnings = []
    if scanned:
        converted = scanned - skipped - failed
        warnings.append({"code": "pdf_ocr", "path": source_path,
                         "message": f"{converted} 个扫描页已转为图片；配置视觉 OCR 后会在后台建立可搜索文字"})
    if skipped:
        warnings.append({"code": "pdf_scan_skipped", "path": source_path,
                         "message": f"{skipped} 个扫描页未转成图片（单份最多转 {PDF_SCAN_MAX_PAGES} 页扫描页，"
                                    f"且图片总量不超过 64MB）；文字页不受影响"})
    if failed:
        warnings.append({"code": "pdf_scan_failed", "path": source_path,
                         "message": f"{failed} 个扫描页无法渲染成图片；文字页不受影响"})
    return _note(title, "\n\n".join(sections), notebook, created_at=created, updated_at=updated,
                 source_path=source_path), assets, warnings


def _enex_file(data: bytes, filename: str, notebook: str) -> tuple[list[dict], list[dict], list[dict]]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ImportFormatError("ENEX 文件已损坏或不是有效的 Evernote 导出") from exc
    notes, assets, warnings = [], [], []
    for idx, en_note in enumerate(root.findall("note"), 1):
        title = (en_note.findtext("title") or f"Evernote 笔记 {idx}").strip()
        content_raw = en_note.findtext("content") or ""
        _, content = _html_to_markdown(content_raw)
        tags = [(t.text or "").strip() for t in en_note.findall("tag") if (t.text or "").strip()]
        for res_index, resource in enumerate(en_note.findall("resource"), 1):
            data_el = resource.find("data")
            try:
                raw = base64.b64decode("".join((data_el.text or "").split()), validate=True) if data_el is not None else b""
            except ValueError:
                raw = b""
            if not raw:
                warnings.append({"code": "enex_resource", "path": title,
                                 "message": f"第 {res_index} 个 Evernote 附件无法解码，已跳过"})
                continue
            mime = resource.findtext("mime") or "application/octet-stream"
            attrs = resource.find("resource-attributes")
            name = attrs.findtext("file-name") if attrs is not None else ""
            ext = mimetypes.guess_extension(mime.split(";", 1)[0]) or ""
            name = name or f"Evernote附件-{res_index}{ext}"
            body_hash = (data_el.attrib.get("hash") if data_el is not None else "") or hashlib.md5(raw).hexdigest()
            key = "enex:" + body_hash
            assets.append(_asset(key, name, raw, mime))
            if f"jianji-asset://{key}" not in content:
                content += f"\n\n[附件：{name}](jianji-asset://{key})"
        notes.append(_note(title, content, notebook or Path(filename).stem, tags,
                           en_note.findtext("created"), en_note.findtext("updated"),
                           source_path=f"{filename}#{idx}"))
    if not notes:
        raise ImportFormatError("ENEX 中没有可导入的笔记")
    return notes, assets, warnings


def _safe_zip_members(zf: zipfile.ZipFile):
    infos = zf.infolist()
    if len(infos) > MAX_ARCHIVE_MEMBERS:
        raise ImportFormatError(f"压缩包文件数超过 {MAX_ARCHIVE_MEMBERS} 个上限")
    total = sum(max(0, i.file_size) for i in infos)
    if total > MAX_ARCHIVE_UNCOMPRESSED:
        raise ImportFormatError("压缩包解压后超过 500MB 上限")
    for info in infos:
        path = PurePosixPath(info.filename.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts:
            raise ImportFormatError("压缩包包含不安全的路径")
    return infos


def _strip_notion_id(name: str) -> str:
    """去掉 Notion 导出目录名末尾的 32 位十六进制 id。
    2026-11 安全专项自查（低危）：原写法 `\\s+[0-9a-f]{32}$` 对「一长串空格后面不是 id」
    的输入是平方级回溯（16000 个空格 1.45 秒）。这里按同一判定语义线性重写（20 万随机样本
    与旧正则差分一致）：id 必须紧贴结尾（结尾换行符除外）、前面至少一个空白；剥完为空或
    不含 id 时返回两端去空白的原名，去完为空则原样返回。"""
    core = name[:-1] if name.endswith("\n") else name  # 正则的 $ 也匹配结尾换行符之前
    if len(core) > 32 and re.fullmatch(r"[0-9a-f]{32}", core[-32:], flags=re.I) and core[-33].isspace():
        return core[:-32].strip() or name
    return name.strip() or name


def _archive_notebook(path: str, source: str, fallback: str) -> str:
    parent = PurePosixPath(path).parent
    parts = [p for p in parent.parts if p not in (".", "笔记", "回收站", "__MACOSX")]
    if source == "notion":
        parts = [_strip_notion_id(p) for p in parts]
    return " › ".join(parts)[:120] if parts else fallback


def _resolve_asset_key(target: str, note_path: str, keys: set[str]) -> str | None:
    target = unescape(target).split("#", 1)[0].split("?", 1)[0]
    target = target.split("|", 1)[0]  # Obsidian ![[image.png|300]] size/alias suffix
    target = target.replace("\\", "/")
    try:
        target = __import__("urllib.parse", fromlist=["unquote"]).unquote(target)
    except Exception:
        pass
    if not target or re.match(r"^(?:https?:|data:|mailto:|jianji-asset:)", target, re.I):
        return None
    if target.startswith("/attachments/"):
        legacy = "附件/" + target[len("/attachments/"):]
        return legacy if legacy in keys else None
    joined = str(PurePosixPath(note_path).parent.joinpath(target))
    normalized = str(PurePosixPath(joined))
    candidates = [normalized, target.lstrip("./"), Path(target).name]
    for candidate in candidates:
        if candidate in keys:
            return candidate
    basename = Path(target).name.lower()
    matches = [k for k in keys if Path(k).name.lower() == basename]
    return matches[0] if len(matches) == 1 else None


def _rewrite_archive_links(note: dict, asset_keys: set[str]):
    source_path = note.get("source_path") or ""
    content = note["content"]

    def standard(match):
        key = _resolve_asset_key(match.group(2), source_path, asset_keys)
        return match.group(1) + "jianji-asset://" + key + match.group(3) if key else match.group(0)

    content = re.sub(r"(\]\()([^\)]+)(\))", standard, content)

    def wiki(match):
        key = _resolve_asset_key(match.group(1), source_path, asset_keys)
        return f"![{Path(match.group(1)).name}](jianji-asset://{key})" if key else match.group(0)

    content = re.sub(r"!\[\[([^\]]+)\]\]", wiki, content)
    note["content"] = content


def _rewrite_archive_note_links(note: dict, notes: list[dict]):
    """Turn relative Markdown/HTML page links into native wikilinks."""
    by_path = {str(PurePosixPath(n.get("source_path") or "")): n["title"] for n in notes}
    by_name = {}
    for path, title in by_path.items():
        by_name.setdefault(Path(path).name.lower(), []).append(title)

    def replace(match):
        raw = unescape(match.group(2))
        path_part, _, anchor = raw.partition("#")
        if not re.search(r"\.(?:md|markdown|html?)$", path_part, re.I):
            return match.group(0)
        joined = str(PurePosixPath(note.get("source_path") or "").parent.joinpath(path_part))
        title = by_path.get(str(PurePosixPath(joined)))
        if not title:
            found = by_name.get(Path(path_part).name.lower(), [])
            title = found[0] if len(found) == 1 else ""
        if not title:
            return match.group(0)
        return "[[" + title + ("#" + anchor if anchor else "") + "]]"

    note["content"] = re.sub(r"(\[[^\]]*\]\()([^\)]+)(\))", replace, note["content"])


def _archive_is_note(source: str, name: str, ext: str) -> bool:
    """简记原生附件目录优先于文件类型，其他来源仍可把同名目录当笔记本。"""
    return ext in _NOTE_MEMBER_EXTS and not (source == "jianji" and name.startswith("附件/"))


def _archive(path: Path | io.BytesIO, filename: str, source: str) -> dict:
    """两种入口共用成员分类和链接解析。磁盘导入只保留附件坐标，写入时再流式复制。"""
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ImportFormatError("不是有效的 ZIP 导入包") from exc
    notes, assets, warnings = [], [], []
    spent_note = spent_asset = 0  # R6 审计 P2：跨成员实际解压累计
    with zf:
        infos = _safe_zip_members(zf)
        names = [i.filename.replace("\\", "/") for i in infos if not i.is_dir()]
        if source == "auto":
            if any(n.startswith(("笔记/", "回收站/")) for n in names):
                source = "jianji"
            elif any(n.lower().endswith(".enex") for n in names):
                source = "evernote"
            elif any(re.search(r"[0-9a-f]{32}\.(?:md|html)$", n, re.I) for n in names):
                source = "notion"
            else:
                source = "obsidian" if any(n.lower().endswith(".md") for n in names) else "files"
        fallback_nb = _clean_name(Path(filename).stem, "导入")
        for info in infos:
            nm = info.filename.replace("\\", "/")
            if info.is_dir() or "__MACOSX" in nm or Path(nm).name.startswith("."):
                continue
            ext = Path(nm).suffix.lower()
            is_note = _archive_is_note(source, nm, ext)
            # R6 审计 P2：累计闸判定放在逐成员 try **之外**（整包级失败，不进 warnings）
            if is_note:
                if spent_note >= IMPORT_NOTE_BYTES_TOTAL:
                    raise ImportFormatError(
                        f"导入包笔记实际解压总量超过 {IMPORT_NOTE_BYTES_TOTAL // (1024 * 1024)}MB 上限（声明体积不可信）")
            elif ext in SAFE_ASSET_EXTS:
                if spent_asset >= IMPORT_ASSET_BYTES_TOTAL:
                    raise ImportFormatError(
                        f"导入包附件实际解压总量超过 {IMPORT_ASSET_BYTES_TOTAL // (1024 * 1024)}MB 上限（声明体积不可信）")
            nb = _archive_notebook(nm, source, fallback_nb)
            try:
                if is_note:
                    # 审计 R5-F3：原判定读的是可伪造的 zip 头 file_size；改为按实际解压
                    # 字节计数，超限即抛（外层收进 warnings 的 file_parse 分支）。
                    try:
                        raw = _read_member_capped(zf, info)
                    except ImportFormatError as exc:
                        warnings.append({"code": "file_too_large", "path": nm, "message": str(exc)})
                        continue
                    spent_note += len(raw)
                    if ext in (".md", ".markdown", ".txt"):
                        note = _markdown_file(raw, Path(nm).name, nb, nm, native=source == "jianji")
                        if source == "notion": note["title"] = _strip_notion_id(note["title"])
                        if nm.startswith("回收站/"): note["deleted"] = True
                        notes.append(note)
                    elif ext in (".html", ".htm"):
                        note = _html_file(raw, Path(nm).name, nb, nm)
                        if source == "notion": note["title"] = _strip_notion_id(note["title"])
                        notes.append(note)
                    elif ext == ".csv" and source == "notion":
                        notes.append(_csv_file(raw, Path(nm).name, nb, nm))
                    elif ext == ".docx":
                        note, extra, warn = _docx_file(raw, Path(nm).name, nb, nm)
                        notes.append(note); assets.extend(extra); warnings.extend(warn)
                    elif ext == ".pdf":
                        note, extra, warn = _pdf_file(raw, Path(nm).name, nb, nm)
                        notes.append(note); assets.extend(extra); warnings.extend(warn)
                    elif ext == ".enex":
                        found, extra, warn = _enex_file(raw, Path(nm).name, nb)
                        notes.extend(found); assets.extend(extra); warnings.extend(warn)
                elif ext in SAFE_ASSET_EXTS:
                    if isinstance(path, io.BytesIO):
                        raw = _read_member_capped(zf, info)
                        spent_asset += len(raw)
                        assets.append(_asset(nm, Path(nm).name, raw))
                        continue
                    digest = hashlib.sha256()
                    actual = 0
                    with zf.open(info) as stream:
                        while True:
                            chunk = stream.read(1024 * 1024)
                            if not chunk:
                                break
                            actual += len(chunk)
                            if actual > IMPORT_MEMBER_MAX_BYTES:
                                raise ImportFormatError(
                                    f"附件实际解压超过 {IMPORT_MEMBER_MAX_BYTES // (1024 * 1024)}MB 上限（声明体积不可信）")
                            digest.update(chunk)
                    spent_asset += actual
                    assets.append({"key": nm, "filename": Path(nm).name,
                                   "ext": ext, "mime": mimetypes.guess_type(nm)[0] or "application/octet-stream",
                                   # 审计 R5-F3 记账收口：size 记实际解压字节，不再信 zip 头声明，
                                   # 否则配额判定基线可被伪造的 file_size 买到。
                                   "size": actual, "sha256": digest.hexdigest(),
                                   "archive_path": str(path), "archive_member": info.filename})
            except ImportFormatError as exc:
                warnings.append({"code": "file_parse", "path": nm, "message": str(exc)})
        keys = {a["key"] for a in assets}
        for note in notes:
            # 原生链接已是简记格式，不按导出文件名猜测目标（同名 .md 附件会被误改成双链）。
            if source != "jianji":
                _rewrite_archive_note_links(note, notes)
            _rewrite_archive_links(note, keys)
        used_keys = {key for key in keys if any("jianji-asset://" + key in n["content"] for n in notes)}
        orphaned = len(keys - used_keys)
        if orphaned:
            warnings.append({"code": "unreferenced_assets", "path": "",
                             "message": f"{orphaned} 个未被任何笔记引用的文件不会写入，避免产生孤立附件"})
        assets = [a for a in assets if a["key"] in used_keys]
    if not notes:
        raise ImportFormatError("导入包中没有找到可转换的笔记文件")
    if source == "obsidian" and any(" › " in n["notebook"] for n in notes):
        warnings.append({"code": "flat_notebooks", "path": "",
                         "message": "Obsidian 多级目录将以“父级 › 子级”名称保留在简记笔记本中"})
    return {"source": source, "notes": notes, "attachments": _dedupe_assets(assets), "warnings": warnings}


def _dedupe_assets(assets: list[dict]) -> list[dict]:
    seen, out = set(), []
    for asset in assets:
        digest = asset.get("sha256") or hashlib.sha256(asset.get("data") or b"").hexdigest()
        identity = (asset["key"], digest)
        if identity in seen:
            continue
        seen.add(identity)
        out.append(asset)
    return out


def parse_import(data: bytes, filename: str, source: str = "auto") -> dict:
    """Parse one upload into a normalized import bundle without side effects."""
    if not data:
        raise ImportFormatError("空文件")
    filename = Path(filename or "import").name
    ext = Path(filename).suffix.lower()
    source = (source or "auto").lower()
    if ext == ".zip":
        bundle = _archive(io.BytesIO(data), filename, source)
    elif ext in (".md", ".markdown", ".txt"):
        bundle = {"source": "markdown", "notes": [_markdown_file(data, filename, "导入", filename)],
                  "attachments": [], "warnings": []}
    elif ext in (".html", ".htm"):
        bundle = {"source": "html", "notes": [_html_file(data, filename, "导入", filename)],
                  "attachments": [], "warnings": []}
    elif ext == ".csv" and source in ("notion", "auto"):
        bundle = {"source": "notion", "notes": [_csv_file(data, filename, "Notion", filename)],
                  "attachments": [], "warnings": []}
    elif ext == ".docx":
        note, assets, warnings = _docx_file(data, filename, "导入", filename)
        bundle = {"source": "docx", "notes": [note], "attachments": assets, "warnings": warnings}
    elif ext == ".pdf":
        note, assets, warnings = _pdf_file(data, filename, "导入", filename)
        bundle = {"source": "pdf", "notes": [note], "attachments": assets, "warnings": warnings}
    elif ext == ".enex":
        notes, assets, warnings = _enex_file(data, filename, Path(filename).stem)
        bundle = {"source": "evernote", "notes": notes, "attachments": assets, "warnings": warnings}
    else:
        raise ImportFormatError("不支持的导入格式；请选择 ZIP、MD、TXT、DOCX、HTML、PDF、CSV 或 ENEX")
    bundle["attachments"] = _dedupe_assets(bundle.get("attachments", []))
    bundle["filename"] = filename
    return bundle


def parse_import_path(path: str | Path, filename: str, source: str = "auto") -> dict:
    """Parse a request spool file; ZIP attachments remain stream references."""
    path = Path(path)
    filename = Path(filename or "import").name
    if path.stat().st_size <= 0:
        raise ImportFormatError("空文件")
    if Path(filename).suffix.lower() == ".zip":
        bundle = _archive(path, filename, (source or "auto").lower())
        bundle["filename"] = filename
        return bundle
    if path.stat().st_size > IMPORT_FILE_RESIDENT_MAX:
        raise ImportFormatError(
            f"该格式需整包解析，单文件上限 {IMPORT_FILE_RESIDENT_MAX // (1024 * 1024)}MB"
            f"（更大文件请打包为 ZIP 导入）")
    return parse_import(path.read_bytes(), filename, source)


def preview_bundle(bundle: dict) -> dict:
    notebooks = sorted({n["notebook"] for n in bundle["notes"] if not n.get("deleted")})
    tags = sorted({tag for n in bundle["notes"] for tag in n.get("tags", [])})
    return {
        "source": bundle.get("source", "files"),
        "filename": bundle.get("filename", ""),
        "notes": len([n for n in bundle["notes"] if not n.get("deleted")]),
        "trashed": len([n for n in bundle["notes"] if n.get("deleted")]),
        "notebooks": len(notebooks),
        "notebookNames": notebooks[:30],
        "tags": len(tags),
        "attachments": len(bundle.get("attachments", [])),
        "attachmentBytes": sum(int(a.get("size") or len(a.get("data") or b"")) for a in bundle.get("attachments", [])),
        "warnings": bundle.get("warnings", []),
        "items": [{"title": n["title"], "notebook": n["notebook"],
                   "sourcePath": n.get("source_path", ""), "deleted": n.get("deleted", False)}
                  for n in bundle["notes"][:100]],
    }
