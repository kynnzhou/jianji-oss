"""Extra high-frequency note importers: SiYuan (.sy.zip) and Joplin (.jex / RAW Markdown ZIP).

Pure standard-library parsers with explicit size/member caps; never touch DB or filesystem.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import mimetypes
import re
import tarfile
from pathlib import Path, PurePosixPath

MAX_SIYUAN_DEPTH = 64
_JOPLIN_ID_RE = re.compile(r"^[0-9a-f]{32}$", re.I)
_JOPLIN_META_KEYS = frozenset({
    "id", "parent_id", "created_time", "updated_time", "is_conflict", "latitude", "longitude",
    "altitude", "author", "source_url", "is_todo", "todo_due", "todo_completed", "source",
    "source_application", "application_data", "order", "user_created_time", "user_updated_time",
    "encryption_cipher_text", "encryption_applied", "markup_language", "is_shared", "share_id",
    "conflict_original_id", "master_key_id", "user_data", "deleted_time", "type_", "note_id", "tag_id",
})


def _parse_ts(val) -> str | None:
    """Parse ISO string, epoch ms/sec, or SiYuan YYYYMMDDHHMMSS into ISO-8601 UTC string."""
    if val is None:
        return None
    s = str(val).strip()
    if not s or s in ("0", "00000000000000"):
        return None
    if re.fullmatch(r"\d{14}", s):
        try:
            d = dt.datetime.strptime(s, "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)
            return d.isoformat().replace("+00:00", "Z")
        except ValueError:
            return None
    if re.fullmatch(r"\d{10,13}", s):
        num = int(s)
        if num > 10_000_000_000:
            num = num / 1000.0
        try:
            return dt.datetime.fromtimestamp(num, tz=dt.timezone.utc).isoformat().replace("+00:00", "Z")
        except (OSError, OverflowError, ValueError):
            return None
    return s


# ==================== SiYuan (.sy JSON AST) ====================

def is_siyuan_zip_names(names: list[str]) -> bool:
    for n in names:
        low = n.replace("\\", "/").lower()
        if low.endswith(".sy") and not low.startswith(("assets/", ".siyuan/", "__macosx/")):
            return True
    return False


def _siyuan_inline(nodes: list, doc_titles: dict[str, str], depth: int) -> str:
    if depth > MAX_SIYUAN_DEPTH or not isinstance(nodes, list):
        return ""
    parts: list[str] = []
    for n in nodes:
        if not isinstance(n, dict):
            continue
        t = n.get("Type") or ""
        data = n.get("Data") or ""
        if t == "NodeText":
            parts.append(str(data))
        elif t == "NodeTextMark":
            content = str(data)
            tmarks = n.get("TextMarkType") or ""
            types = set(tmarks.split())
            if "code" in types:
                content = f"`{content}`"
            if "bold" in types or "strong" in types:
                content = f"**{content}**"
            if "italic" in types or "em" in types:
                content = f"*{content}*"
            if "strike" in types or "s" in types:
                content = f"~~{content}~~"
            if "mark" in types:
                content = f"=={content}=="
            if "tag" in types:
                tag = content.strip().lstrip("#").rstrip("#")
                content = f"#{tag}" if tag else ""
            if "a" in types:
                href = n.get("TextMarkAHref") or ""
                if href:
                    content = f"[{content or href}]({href})"
            if "block-ref" in types:
                bid = (n.get("TextMarkBlockRefID") or "").strip()
                label = (content or (doc_titles.get(bid, "") if bid else "")).replace('"', '\\"')
                if bid and bid in doc_titles:
                    content = f"[[{doc_titles[bid]}]]"
                elif bid:
                    content = f'(({bid} "{label or bid}"))'
                elif label:
                    content = label
            if "inline-math" in types:
                content = f"${content}$"
            parts.append(content)
        elif t == "NodeCodeSpanContent":
            parts.append(f"`{data}`")
        elif t == "NodeStrong":
            parts.append("**" + _siyuan_inline(n.get("Children") or [], doc_titles, depth + 1) + "**")
        elif t == "NodeEmphasis":
            parts.append("*" + _siyuan_inline(n.get("Children") or [], doc_titles, depth + 1) + "*")
        elif t == "NodeStrikethrough":
            parts.append("~~" + _siyuan_inline(n.get("Children") or [], doc_titles, depth + 1) + "~~")
        elif t == "NodeTag":
            inner = _siyuan_inline(n.get("Children") or [], doc_titles, depth + 1).strip() or str(data).strip("#")
            if inner:
                parts.append(f"#{inner}")
        elif t == "NodeLink":
            text = _siyuan_inline(n.get("Children") or [], doc_titles, depth + 1)
            if not text:
                for ch in n.get("Children") or []:
                    if isinstance(ch, dict) and ch.get("Type") == "NodeLinkText":
                        text = ch.get("Data") or ""
                        break
            dest = ""
            for ch in n.get("Children") or []:
                if isinstance(ch, dict) and ch.get("Type") == "NodeLinkDest":
                    dest = ch.get("Data") or ""
                    break
            parts.append(f"[{text or dest}]({dest})" if dest else text)
        elif t == "NodeImage":
            alt = ""
            dest = ""
            for ch in n.get("Children") or []:
                if not isinstance(ch, dict):
                    continue
                ct = ch.get("Type") or ""
                if ct == "NodeLinkText" or ct == "NodeImageText":
                    alt = ch.get("Data") or alt
                elif ct == "NodeLinkDest":
                    dest = ch.get("Data") or ""
                else:
                    for sub in ch.get("Children") or []:
                        if isinstance(sub, dict) and sub.get("Type") == "NodeLinkDest":
                            dest = sub.get("Data") or dest
            parts.append(f"![{alt or Path(dest).name or 'image'}]({dest})" if dest else alt)
        elif t in ("NodeHardBreak", "NodeSoftBreak"):
            parts.append("\n")
        elif t == "NodeInlineMathContent":
            parts.append(f"${data}$")
        elif t == "NodeBackslash":
            parts.append(str(data))
        elif t == "NodeBlockRef":
            inner = _siyuan_inline(ch, doc_titles, depth + 1).strip()
            parts.append(inner)
        elif n.get("Children"):
            parts.append(_siyuan_inline(n.get("Children") or [], doc_titles, depth + 1))
        elif data:
            parts.append(str(data))
    return "".join(parts)


def _siyuan_table(node: dict, doc_titles: dict[str, str], depth: int) -> str:
    rows: list[list[str]] = []
    for sec in node.get("Children") or []:
        if not isinstance(sec, dict):
            continue
        st = sec.get("Type") or ""
        if st in ("NodeTableHead", "NodeTableRow"):
            row_nodes = sec.get("Children") or [] if st == "NodeTableRow" else [
                r for h in (sec.get("Children") or []) if isinstance(h, dict) for r in (h.get("Children") or [])
            ]
            cells = []
            for cell in row_nodes:
                if isinstance(cell, dict) and cell.get("Type") == "NodeTableCell":
                    txt = _siyuan_inline(cell.get("Children") or [], doc_titles, depth + 1).replace("\n", " ").replace("|", "\\|").strip()
                    cells.append(txt)
            if cells:
                rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    for r in rows[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _siyuan_blocks(nodes: list, doc_titles: dict[str, str], depth: int = 0, indent: int = 0) -> list[str]:
    if depth > MAX_SIYUAN_DEPTH or not isinstance(nodes, list):
        return []
    out: list[str] = []
    pad = "  " * indent
    for n in nodes:
        if not isinstance(n, dict):
            continue
        t = n.get("Type") or ""
        ch = n.get("Children") or []
        if t == "NodeHeading":
            lvl = 1
            m = re.search(r"\d+", str(n.get("HeadingLevel") or "1"))
            if m:
                lvl = max(1, min(6, int(m.group(0))))
            txt = _siyuan_inline(ch, doc_titles, depth + 1).strip()
            if txt:
                out.append(f"{'#' * lvl} {txt}")
        elif t == "NodeParagraph":
            txt = _siyuan_inline(ch, doc_titles, depth + 1).strip()
            if txt:
                out.append(pad + txt)
        elif t == "NodeBlockquote":
            inner = "\n\n".join(_siyuan_blocks(ch, doc_titles, depth + 1, 0))
            if inner:
                out.append("\n".join(("> " + line if line else ">") for line in inner.splitlines()))
        elif t == "NodeCallout":
            inner = "\n\n".join(_siyuan_blocks(ch, doc_titles, depth + 1, 0))
            if inner:
                out.append("\n".join(("> " + line if line else ">") for line in inner.splitlines()))
        elif t == "NodeCodeBlock":
            lang = str(n.get("CodeBlockInfo") or "").strip()
            code = ""
            for sub in ch:
                if isinstance(sub, dict) and sub.get("Type") == "NodeCodeBlockCode":
                    code = str(sub.get("Data") or "")
                    break
            out.append(f"```{lang}\n{code.rstrip()}\n```")
        elif t == "NodeMathBlock":
            math = str(n.get("Data") or "").strip()
            if math:
                out.append(f"$$\n{math}\n$$")
        elif t == "NodeThematicBreak":
            out.append("---")
        elif t == "NodeTable":
            tbl = _siyuan_table(n, doc_titles, depth + 1)
            if tbl:
                out.append(tbl)
        elif t == "NodeList":
            ordered = str(n.get("ListData") or "").lower() == "true"
            for idx, item in enumerate(ch, 1):
                if not isinstance(item, dict):
                    continue
                prefix = f"{idx}. " if ordered else "- "
                item_blocks = _siyuan_blocks(item.get("Children") or [], doc_titles, depth + 1, indent + 1)
                if not item_blocks:
                    continue
                first = item_blocks[0].lstrip()
                out.append(f"{pad}{prefix}{first}")
                for extra in item_blocks[1:]:
                    out.append(extra)
        elif t in ("NodeSuperBlock", "NodeListItem", "NodeDocument", "NodeBlock"):
            out.extend(_siyuan_blocks(ch, doc_titles, depth + 1, indent))
        elif n.get("Children"):
            out.extend(_siyuan_blocks(ch, doc_titles, depth, indent))
        elif n.get("Data"):
            out.append(pad + str(n.get("Data")).strip())
    return [x for x in out if x]


def parse_siyuan_doc(raw: bytes, filename: str, notebook: str, source_path: str) -> tuple[dict, list[str]]:
    """Parse one SiYuan .sy JSON file into a normalized note dict + extracted tags."""
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        raise ValueError("思源 .sy 文档 JSON 解析失败") from exc
    if not isinstance(doc, dict) or doc.get("Type") != "NodeDocument":
        raise ValueError("不是有效的思源 .sy 文档")
    props = doc.get("Properties") if isinstance(doc.get("Properties"), dict) else {}
    title = str(props.get("title") or props.get("name") or "").strip() or Path(filename).stem
    created = _parse_ts(props.get("created") or (doc.get("ID") or "")[:14])
    updated = _parse_ts(props.get("updated"))
    blocks = _siyuan_blocks(doc.get("Children") or [], {}, 0, 0)
    content = "\n\n".join(blocks)[:5_000_000]
    tags: list[str] = []
    raw_tags = str(props.get("tags") or "").strip()
    if raw_tags:
        for t in re.split(r"[,，\s]+", raw_tags):
            t = t.strip().lstrip("#").rstrip("#")
            if t and t not in tags:
                tags.append(t)
    for m in re.finditer(r"(?:^|\s)#([^\s#\[\]()]+)", content):
        tg = m.group(1).strip()
        if tg and tg not in tags and not re.fullmatch(r"[0-9a-fA-F]{6}", tg):
            tags.append(tg)
    note = {
        "title": title[:120],
        "content": content,
        "notebook": notebook or "思源笔记",
        "tags": tags[:30],
        "created_at": created,
        "updated_at": updated,
        "pinned": False,
        "source_path": source_path,
        "_siyuan_id": str(doc.get("ID") or "").strip(),
    }
    return note, tags


def rewrite_siyuan_refs(notes: list[dict]) -> None:
    """Rewrite SiYuan ((blockId "anchor")) into [[docTitle]] when target doc is in the same archive."""
    by_doc_id = {n.get("_siyuan_id"): n["title"] for n in notes if n.get("_siyuan_id")}
    for n in notes:
        n.pop("_siyuan_id", None)
        if not by_doc_id:
            continue
        def repl(m):
            bid = m.group(1)
            anchor = (m.group(2) or "").strip().strip('"')
            target = by_doc_id.get(bid)
            if target:
                return f"[[{target}]]"
            return anchor or m.group(0)
        n["content"] = re.sub(r'\(\(([0-9a-zA-Z_-]{12,32})(?:\s+("[^"]*"))?\)\)', repl, n["content"])


# ==================== Joplin (.jex / RAW Markdown ZIP) ====================

def parse_joplin_md_meta(text: str) -> tuple[str, str, dict[str, str]] | None:
    """Detect and split Joplin trailing `key: value` metadata block.
    Returns (title_line, body, meta_dict) if valid Joplin record, else None.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    # Scan backwards across trailing key: value lines (skipping blank lines)
    end = len(lines)
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    meta: dict[str, str] = {}
    idx = end - 1
    while idx >= 0:
        line = lines[idx]
        if not line.strip():
            break
        m = re.match(r"^([a-z0-9_]+):\s*(.*)$", line)
        if not m or m.group(1) not in _JOPLIN_META_KEYS:
            break
        meta[m.group(1)] = m.group(2).strip()
        idx -= 1
    if "id" not in meta or "type_" not in meta or not _JOPLIN_ID_RE.match(meta["id"]):
        return None
    body_start = idx
    while body_start > 0 and not lines[body_start - 1].strip():
        body_start -= 1
    title_line = lines[0].strip() if lines else ""
    body = "\n".join(lines[1:body_start]).strip()
    return title_line, body, meta


def is_joplin_md_bytes(raw: bytes) -> bool:
    try:
        text = raw.decode("utf-8-sig", errors="replace")[:8192]
    except Exception:
        return False
    parsed = parse_joplin_md_meta(text)
    return parsed is not None and parsed[2].get("type_") in ("1", "2", "4", "6")


def is_joplin_zip(zf, infos: list) -> bool:
    checked = 0
    for info in infos:
        if info.is_dir():
            continue
        nm = info.filename.replace("\\", "/")
        if not nm.lower().endswith(".md") or "__MACOSX" in nm:
            continue
        try:
            with zf.open(info) as s:
                sample = s.read(8192)
            if is_joplin_md_bytes(sample):
                return True
        except Exception:
            continue
        checked += 1
        if checked >= 5:
            break
    return False


def _joplin_folder_path(folder_id: str, folders: dict[str, tuple[str, str]]) -> str:
    parts: list[str] = []
    seen: set[str] = set()
    cur = folder_id
    while cur and cur in folders and cur not in seen:
        seen.add(cur)
        name, parent = folders[cur]
        if name:
            parts.append(name)
        cur = parent
    parts.reverse()
    return "/".join(parts)[:120]


def _build_joplin_bundle(records: list[tuple[str, str, dict[str, str], str]],
                         resources: list[dict], filename: str) -> dict:
    folders: dict[str, tuple[str, str]] = {}
    tags_by_id: dict[str, str] = {}
    note_tag_pairs: list[tuple[str, str]] = []
    raw_notes: list[tuple[str, str, dict[str, str], str]] = []

    for title, body, meta, src_path in records:
        tp = meta.get("type_")
        if tp == "2":
            folders[meta["id"]] = (title or "未命名笔记本", meta.get("parent_id", ""))
        elif tp == "4":
            tags_by_id[meta["id"]] = title.lstrip("#").strip()
        elif tp == "6":
            nid, tid = meta.get("note_id", ""), meta.get("tag_id", "")
            if nid and tid:
                note_tag_pairs.append((nid, tid))
        elif tp == "1":
            if meta.get("is_conflict") == "1":
                continue
            raw_notes.append((title, body, meta, src_path))

    note_tags: dict[str, list[str]] = {}
    for nid, tid in note_tag_pairs:
        tname = tags_by_id.get(tid)
        if tname:
            lst = note_tags.setdefault(nid, [])
            if tname not in lst:
                lst.append(tname)

    res_by_id: dict[str, str] = {}
    for a in resources:
        rid = str(a.get("key") or "").split(":", 1)[-1]
        if rid:
            res_by_id[rid] = a["key"]
            stem = rid.split(".", 1)[0]
            res_by_id.setdefault(stem, a["key"])

    notes: list[dict] = []
    fallback_nb = Path(filename).stem if filename.lower() not in ("joplin", "export", "raw") else "Joplin"
    for idx, (title, body, meta, src_path) in enumerate(raw_notes, 1):
        nid = meta["id"]
        nb = _joplin_folder_path(meta.get("parent_id", ""), folders) or fallback_nb
        content = body
        src_url = (meta.get("source_url") or "").strip()
        if src_url and src_url not in content:
            content = (content + f"\n\n[原文链接]({src_url})").strip()

        def _res_repl(m):
            rid = m.group(1)
            key = res_by_id.get(rid) or res_by_id.get(rid.split(".", 1)[0])
            return f"jianji-asset://{key}" if key else m.group(0)

        content = re.sub(r":/([0-9a-f]{32}(?:\.[A-Za-z0-9_-]+)?)", _res_repl, content, flags=re.I)
        notes.append({
            "title": (title or f"Joplin 笔记 {idx}")[:120],
            "content": content[:5_000_000],
            "notebook": nb or "Joplin",
            "tags": note_tags.get(nid, [])[:30],
            "created_at": _parse_ts(meta.get("user_created_time") or meta.get("created_time")),
            "updated_at": _parse_ts(meta.get("user_updated_time") or meta.get("updated_time")),
            "pinned": False,
            "source_path": src_path,
        })

    warnings = []
    if not notes:
        warnings.append({"code": "joplin_empty", "path": filename, "message": "Joplin 导出包里没有找到可导入的笔记"})
    return {"source": "joplin", "notes": notes, "attachments": resources, "warnings": warnings}


def parse_joplin_jex(data: bytes, filename: str, *,
                     max_members: int = 10_000,
                     member_max: int = 10 * 1024 * 1024,
                     note_total_max: int = 64 * 1024 * 1024,
                     asset_total_max: int = 512 * 1024 * 1024) -> dict:
    """Parse a Joplin .jex (POSIX tar) export archive safely under explicit byte/count caps."""
    try:
        tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except (tarfile.TarError, OSError) as exc:
        raise ValueError("JEX 文件已损坏或不是有效的 Joplin 导出包") from exc
    records: list[tuple[str, str, dict[str, str], str]] = []
    resources: list[dict] = []
    spent_note = spent_asset = 0
    seen_res_ids: set[str] = set()
    with tf:
        for count, member in enumerate(tf, 1):
            if count > max_members:
                raise ValueError(f"JEX 成员数超过 {max_members} 上限")
            if not member.isfile():
                continue
            nm = member.name.replace("\\", "/").lstrip("./")
            if not nm or ".." in PurePosixPath(nm).parts or Path(nm).name.startswith("."):
                continue
            if member.size > member_max:
                continue
            fobj = tf.extractfile(member)
            if fobj is None:
                continue
            raw = fobj.read(member_max + 1)
            if len(raw) > member_max:
                continue
            ext = Path(nm).suffix.lower()
            if nm.lower().startswith("resources/") or nm.lower() == "resources":
                if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg",
                               ".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md", ".csv", ".json",
                               ".zip", ".mp3", ".wav", ".ogg", ".m4a", ".webm", ".mp4"):
                    continue
                spent_asset += len(raw)
                if spent_asset > asset_total_max:
                    raise ValueError("JEX 附件总量超过上限")
                rid = Path(nm).name
                if rid in seen_res_ids:
                    continue
                seen_res_ids.add(rid)
                resources.append({
                    "key": f"joplin:{rid}",
                    "filename": rid,
                    "ext": ext,
                    "mime": mimetypes.guess_type(rid)[0] or "application/octet-stream",
                    "size": len(raw),
                    "data": raw,
                })
            elif ext == ".md":
                spent_note += len(raw)
                if spent_note > note_total_max:
                    raise ValueError("JEX 笔记总量超过上限")
                parsed = parse_joplin_md_meta(raw.decode("utf-8-sig", errors="replace"))
                if parsed is not None:
                    title, body, meta = parsed
                    records.append((title, body, meta, nm))
    return _build_joplin_bundle(records, resources, filename)
