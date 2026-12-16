# -*- coding: utf-8 -*-
"""「只改一段 / 末尾追加」的纯计算（Round54）——外部 AI 改笔记不必「读全文 → 整篇写回」。

只做字符串层面的判断，不碰网络和数据库。成与不成的原因都是一句可以直接讲给调用方听的话：
不能进行时抛 ReplaceError，接口层原样作为错误说明返回。

换行风格（CRLF / CR / LF）视为相同：匹配时不必猜笔记用的是哪种换行；写进去的新文字
跟随笔记自己的换行风格，不在一篇笔记里混出两种换行。
"""

REPLACE_OLD_MAX = 20_000   # 被替换的原文上限（字符数）——再长就该整篇更新
REPLACE_NEW_MAX = 200_000  # 替换后的新文字上限
APPEND_TEXT_MAX = 200_000  # 一次追加的内容上限

NOT_FOUND_MSG = ("笔记里没有找到这段原文——原文要与笔记里的文字一字不差（包括空格和标点）；"
                 "请重新读取笔记，从里面原样复制一段后再试")


class ReplaceError(ValueError):
    """这次改动不能进行；str(e) 是可以直接讲给调用方听的原因。"""


def _to_lf(text: str):
    """把 CRLF / CR 统一成 LF。返回 (统一后的文本, 下标对照表)。

    原文不含 \\r 时对照表为 None（统一前后完全相同）。对照表[i] = 统一后第 i 个字符在原文里的
    起始下标，末尾多一项 = 原文长度——匹配结果由它换算回原文下标，CRLF 的一对永远整体替换。"""
    if "\r" not in text:
        return text, None
    out, pos, i = [], [], 0
    while True:
        j = text.find("\r", i)
        if j < 0:
            break
        out.append(text[i:j])
        pos.extend(range(i, j))
        out.append("\n")
        pos.append(j)
        i = j + (2 if text.startswith("\n", j + 1) else 1)
    out.append(text[i:])
    pos.extend(range(i, len(text)))
    pos.append(len(text))
    return "".join(out), pos


def _break_style(content: str) -> str:
    """笔记自己在用的换行：有 CRLF 就是 CRLF，其次 CR，其余都是 LF。"""
    if "\r\n" in content:
        return "\r\n"
    return "\r" if "\r" in content else "\n"


def _find_all(text: str, needle: str) -> list:
    """needle 在 text 里的全部匹配，从左到右、互不重叠（与 str.replace 同口径）：[(起点, 终点)]。"""
    spans, start = [], 0
    while True:
        i = text.find(needle, start)
        if i < 0:
            return spans
        spans.append((i, i + len(needle)))
        start = i + len(needle)


def plan_replace(content, old, new, replace_all: bool = False):
    """把 content 里的 old 换成 new，返回 (新正文, 替换了几处)。

    old 必须一字不差；默认只出现一处才改——找不到、或者出现多处而又没要求全部替换，都不改并抛
    ReplaceError（调用方据此重新读取、取更独特的一段再试）。new 可以是空串（删掉这一段）。"""
    content, old, new = str(content or ""), str(old or ""), str(new or "")
    if not old:
        raise ReplaceError("要替换的原文字不能为空")
    if len(old) > REPLACE_OLD_MAX:
        raise ReplaceError(f"要替换的原文字太长（最多 {REPLACE_OLD_MAX} 字）——整篇重写请改用更新笔记")
    if len(new) > REPLACE_NEW_MAX:
        raise ReplaceError(f"新文字太长（最多 {REPLACE_NEW_MAX} 字）")
    text, at = _to_lf(content)
    old_lf, _ = _to_lf(old)
    new_lf, _ = _to_lf(new)
    if old_lf == new_lf:
        raise ReplaceError("新文字和原文字相同，笔记没有变化")
    spans = _find_all(text, old_lf)
    if not spans:
        raise ReplaceError(NOT_FOUND_MSG)
    if len(spans) > 1 and not replace_all:
        raise ReplaceError(f"这段原文在笔记里出现了 {len(spans)} 处，无法确定改哪一处——"
                           "请多带一些上下文，让它在笔记里只出现一处；确实每一处都要改，可以要求全部替换")
    piece = new_lf.replace("\n", _break_style(content))
    for s, e in reversed(spans):  # 从后往前替换，前面的下标不会串位
        if at is not None:
            s, e = at[s], at[e]
        content = content[:s] + piece + content[e:]
    return content, len(spans)


def plan_append(content, text) -> str:
    """在末尾追加一段：已有内容时去掉结尾空白、空一行再接上；笔记本来是空的就直接写入。"""
    content, text = str(content or ""), str(text or "")
    if not text.strip():
        raise ReplaceError("追加的内容不能为空")
    if len(text) > APPEND_TEXT_MAX:
        raise ReplaceError(f"一次追加的内容太长（最多 {APPEND_TEXT_MAX} 字）")
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", _break_style(content))
    if not content.strip():
        return text
    br = _break_style(content)
    return content.rstrip() + br + br + text
