#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从网页原样提取性格定义与性格台词表，生成桌面端 Python 数据模块。"""
import json
import os
import pprint
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = os.path.join(ROOT, "web", "刘看山收藏夹.html")


def extract_block(src, marker):
    """从 marker 处的 { 或 [ 开始，找到配对的结束符（跳过字符串与注释）。"""
    p = src.find(marker)
    if p < 0:
        raise SystemExit("marker not found: " + marker)
    open_at = p + len(marker) - 1
    opener = src[open_at]
    closer = {"{": "}", "[": "]"}[opener]
    depth = 0
    i = open_at
    quote = None
    comment = None  # 'line' or 'block'
    while i < len(src):
        c = src[i]
        nxt = src[i + 1] if i + 1 < len(src) else ""
        if comment == "line":
            if c == "\n":
                comment = None
            i += 1
            continue
        if comment == "block":
            if c == "*" and nxt == "/":
                comment = None
                i += 2
                continue
            i += 1
            continue
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c == "/" and nxt == "/":
            comment = "line"
            i += 2
            continue
        if c == "/" and nxt == "*":
            comment = "block"
            i += 2
            continue
        if c in ("'", '"', "`"):
            quote = c
            i += 1
            continue
        if c == opener:
            depth += 1
        elif c == closer:
            depth -= 1
            if depth == 0:
                return src[open_at:i + 1]
        i += 1
    raise SystemExit("unbalanced block: " + marker)


def main():
    html = open(HTML, encoding="utf-8").read()
    personas = extract_block(html, "const PERSONAS = [")
    lines = extract_block(html, "const PERSONA_LINES = {")
    act_meta = extract_block(html, "const ACT_META = {")
    js_tmp = os.path.join(ROOT, "scripts", "_persona_src.js")
    with open(js_tmp, "w", encoding="utf-8") as f:
        f.write("const PERSONAS = " + personas + ";\n")
        f.write("const PERSONA_LINES = " + lines + ";\n")
        f.write("const ACT_META = " + act_meta + ";\n")
    node = "node"
    runner = (
        "const fs=require('fs');"
        "const src=fs.readFileSync(process.argv[1],'utf8');"
        "const out=new Function(src+'\\nreturn {PERSONAS,PERSONA_LINES,ACT_META};')();"
        "process.stdout.write(JSON.stringify(out));"
    )
    r = subprocess.run([node, "-e", runner, js_tmp], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise SystemExit("node eval failed: " + r.stderr)
    data = json.loads(r.stdout)
    os.remove(js_tmp)

    # 生成 Python 模块（用 json.dumps 保证中文与转义安全）
    act_default = {k: v.get("text", "") for k, v in data["ACT_META"].items() if isinstance(v, dict)}
    poke_default = {
        "head": ["呼噜呼噜～摸头好舒服", "再摸一下嘛，今天也拜托你啦", "摸摸头，精神好一点啦"],
        "belly": ["诶！别戳肚子啦～", "戳我干嘛，是不是该看看行程了", "痒痒的！哼"],
        "foot": ["脚脚不许挠！", "嘿嘿，站不稳啦", "轻点轻点～"],
    }
    py = "# -*- coding: utf-8 -*-\n"
    py += '"""从网页原样提取的性格定义与台词表（自动生成，勿手改）。"""\n\n'
    py += "PERSONAS = " + pprint.pformat(data["PERSONAS"], width=110, sort_dicts=False) + "\n\n"
    py += "ACT_DEFAULT = " + pprint.pformat(act_default, width=110, sort_dicts=False) + "\n\n"
    py += "POKE_DEFAULT = " + pprint.pformat(poke_default, width=110, sort_dicts=False) + "\n\n"
    py += "PERSONA_LINES = " + pprint.pformat(data["PERSONA_LINES"], width=110, sort_dicts=False) + "\n"
    out = os.path.join(ROOT, "persona_data.py")
    with open(out, "w", encoding="utf-8") as f:
        f.write(py)

    print("PERSONAS:", len(data["PERSONAS"]), [p["id"] for p in data["PERSONAS"]])
    for k, v in data["PERSONA_LINES"].items():
        print("  lines[%s]: %d keys" % (k, len(v) if v else 0))
    print("written:", out)


if __name__ == "__main__":
    main()
