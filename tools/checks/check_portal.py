#!/usr/bin/env python3
"""校验无屏配网页面：ke_web.c 里那段内联 HTML/JS 是否还能用。

设备上没有屏幕，配网页就是它唯一的设置界面；这段 HTML 是一整个 C 字符串
字面量，改的时候少个引号、错个转义，编译器不会报错，但手机打开就是白页
—— 只能上板才能发现。所以放进 CI。

检查三件事：
  1. 从 C 字面量里还原出 HTML（转义错位会在这里露馅）
  2. 标签闭合 + 表单字段齐全（ssid/pass/url/code，可选 ca）
  3. 内联 <script> 能被 node 解析

用法： python3 tools/checks/check_portal.py
"""

from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "firmware/kinecho_check/ap/ke_web.c"

# 表单里必须有的字段名（和 ke_web.c 的 form_field() 调用对应）
REQUIRED_FIELDS = {"ssid", "pass", "url", "code"}
OPTIONAL_FIELDS = {"ca"}

# 这些不是"空元素"，必须成对出现
VOID_TAGS = {"meta", "input", "br", "link", "img", "hr", "area", "base", "col", "source"}


def extract_c_string(path: pathlib.Path, symbol: str) -> str:
    """把 `static const char <symbol>[] = "..." "...";` 还原成真实字符串。

    只处理 C 里实际会用的转义（\\n \\" \\\\ \\'），其余字节原样保留 ——
    用 codecs 的 unicode_escape 会把 UTF-8 中文按 latin-1 解坏。
    """
    src = path.read_text(encoding="utf-8")
    try:
        start = src.index(f"{symbol}[] =")
    except ValueError:
        sys.exit(f"!! 在 {path.name} 里找不到 {symbol}[] = 定义")

    # 从等号到下一个 C 语句结束（行首的另一个 /* 注释或文件里的下一个 ';'）
    rest = src[start:]
    end = rest.index('";\n')
    block = rest[: end + 2]

    parts = re.findall(r'"((?:[^"\\]|\\.)*)"', block)
    if not parts:
        sys.exit(f"!! {symbol} 里没有字符串字面量")

    def unescape(s: str) -> str:
        return (s.replace("\\\\", "\x00")     # 先护住 \\ 防止后续误替换
                 .replace('\\"', '"')
                 .replace("\\'", "'")
                 .replace("\\n", "\n")
                 .replace("\\t", "\t")
                 .replace("\x00", "\\"))

    return "".join(unescape(p) for p in parts)


class Balance(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag not in VOID_TAGS:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID_TAGS:
            return
        if not self.stack:
            self.errors.append(f"多余的 </{tag}>")
        elif self.stack[-1] != tag:
            self.errors.append(f"</{tag}> 对不上，当前打开的是 <{self.stack[-1]}>")
            if tag in self.stack:
                while self.stack and self.stack.pop() != tag:
                    pass
        else:
            self.stack.pop()


def main() -> int:
    if not SRC.exists():
        sys.exit(f"!! 找不到 {SRC}")

    html = extract_c_string(SRC, "s_page")
    print(f"配网页：{len(html.encode('utf-8'))} 字节")

    problems: list[str] = []

    # 1) 标签闭合
    parser = Balance()
    parser.feed(html)
    parser.close()
    problems += [f"HTML: {e}" for e in parser.errors]
    if parser.stack:
        problems.append(f"HTML: 未闭合的标签 {parser.stack}")

    # 2) 表单字段：只看 input / textarea 上的 name=（meta 也有 name，不能全字段扫）
    names: set[str] = set()
    for frag in re.split(r"<(?:input|textarea)\b", html)[1:]:
        frag = frag.split(">", 1)[0]
        # 属性值后面必须跟空白或 >，否则 name=codeX 会被当成 code
        found = re.search(r"\bname=([a-z_]+)(?=[\s>])", frag)
        if found:
            names.add(found.group(1))
    missing = REQUIRED_FIELDS - names
    if missing:
        problems.append(f"表单缺字段：{sorted(missing)}")
    extra = names - REQUIRED_FIELDS - OPTIONAL_FIELDS
    if extra:
        problems.append(f"表单多出未处理的字段：{sorted(extra)}（记得同步 /save 的解析）")

    # 3) 根证书输入框的 id 必须和 JS 里 getElementById 一致 —— 这里踩过一次坑
    if "getElementById('cafile')" in html and "id=cafile" not in html:
        problems.append("JS 引用了 cafile 元素，但 HTML 里没有 id=cafile")

    # 4) 内联 JS 交给 node 做语法检查
    match = re.search(r"<script>(.*?)</script>", html, re.S)
    if not match:
        problems.append("找不到 <script> 块")
    else:
        node = shutil.which("node")
        if not node:
            problems.append("环境里没有 node，无法校验 JS 语法（CI 上装了 node，本地可跳过）")
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                             encoding="utf-8") as fh:
                fh.write(match.group(1))
                js_path = fh.name
            try:
                res = subprocess.run([node, "--check", js_path],
                                     capture_output=True, text=True)
                if res.returncode != 0:
                    problems.append("JS 语法错误：\n" + (res.stderr or res.stdout).strip())
            finally:
                pathlib.Path(js_path).unlink(missing_ok=True)

    if problems:
        print("\n配网页检查未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1

    print("配网页检查通过：标签闭合、表单字段齐全、JS 可解析")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
