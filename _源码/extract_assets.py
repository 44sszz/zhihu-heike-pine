# -*- coding: utf-8 -*-
"""从刘看山收藏夹 HTML 提取立绘 + 服装图层，生成桌宠需要的透明 PNG。
用法: python scripts/extract_assets.py
"""
import os, re, base64, subprocess, sys, html as htmlmod

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
OUTFITS = os.path.join(ASSETS, "outfits")
TMP = os.path.join(ROOT, "scripts", "_render_tmp")
os.makedirs(OUTFITS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)

SRC = os.path.join(ROOT, "web", "刘看山收藏夹.html")
EDGE = r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
# Edge 的 headless 在某些版本上会静默输出 0 字节，优先用 playwright 缓存的 headless shell
_SHELL = os.path.expanduser(
    r"~/AppData/Local/ms-playwright/chromium_headless_shell-1243/"
    r"chrome-headless-shell-win64/chrome-headless-shell.exe")
BROWSER = _SHELL if os.path.exists(_SHELL) else EDGE

W, H = 449, 616

# --- 17 件服装的 id（来自网页 OUTFITS 的 slot 项，none 除外） ---
CLOTHES = ["beret","catear","tie","collar","sweater","raincoat","coffee",
           "book","tophat","scarf","dino","melon","vest","grad","crown","phones","bag"]

def read_src():
    with open(SRC, encoding="utf-8") as f:
        return f.read()

def extract_pet_png(html):
    m = re.search(r'id="mascot-img" src="data:image/png;base64,([A-Za-z0-9+/=]+)"', html)
    if not m:
        raise RuntimeError("未找到 mascot-img 立绘")
    data = base64.b64decode(m.group(1))
    p = os.path.join(ASSETS, "pet.png")
    with open(p, "wb") as f:
        f.write(data)
    print("立绘写入:", p, len(data), "bytes")

def extract_outfit_svg(html):
    i = html.find('<div id="mascot-outfit"')
    s = html.find("<svg", i)
    e = html.find("</svg>", s) + len("</svg>")
    svg = html[s:e]
    # 确保 viewBox 正确、尺寸铺满
    svg = svg.replace('viewBox="0 0 449 616"',
                      'viewBox="0 0 449 616" width="%d" height="%d"' % (W, H), 1)
    return svg

def render_html(svg, show_id, with_pet):
    """show_id=None 表示只渲染立绘；否则只显示该件服装（不含立绘）。"""
    pet_img = ""
    if with_pet:
        with open(os.path.join(ASSETS, "pet.png"), "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        pet_img = ('<img src="data:image/png;base64,%s" '
                   'style="position:absolute;left:0;top:0;width:%dpx;height:%dpx">' % (b64, W, H))
    css = ".ow{display:none!important}"
    if show_id:
        css += ".ow.%s{display:block!important}" % show_id
    return """<!DOCTYPE html><html><head><meta charset="utf-8"><style>
    *{margin:0;padding:0;box-sizing:border-box}
    html,body{width:%dpx;height:%dpx;overflow:hidden;background:transparent}
    #wrap{position:relative;width:%dpx;height:%dpx}
    #outfit{position:absolute;left:0;top:0}
    #outfit svg{display:block;width:%dpx;height:%dpx}
    %s
    </style></head><body><div id="wrap">%s<div id="outfit">%s</div></div></body></html>""" % (
        W, H, W, H, W, H, css, pet_img, svg)

def edge_render(html_path, png_path):
    url = "file:///" + html_path.replace("\\", "/")
    cmd = [BROWSER, "--headless=new", "--disable-gpu", "--hide-scrollbars",
           "--default-background-color=00000000", "--force-device-scale-factor=1",
           "--window-size=%d,%d" % (W, H),
           "--screenshot=" + png_path, url]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    if not os.path.exists(png_path) or os.path.getsize(png_path) < 500:
        # chrome-headless-shell 不认 --headless=new，去掉再试一次
        cmd = [c for c in cmd if not c.startswith("--headless")]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)

def main():
    html = read_src()
    extract_pet_png(html)
    svg = extract_outfit_svg(html)
    with open(os.path.join(TMP, "outfit.svg"), "w", encoding="utf-8") as f:
        f.write(svg)
    print("服装 SVG 提取完成, 长度", len(svg))

    for cid in CLOTHES:
        h = render_html(svg, cid, with_pet=False)
        hp = os.path.join(TMP, "c_%s.html" % cid)
        pp = os.path.join(OUTFITS, "%s.png" % cid)
        with open(hp, "w", encoding="utf-8") as f:
            f.write(h)
        edge_render(hp, pp)
        print("渲染服装:", cid, "->", os.path.basename(pp))

    # 组合预览图（立绘+全部服装，仅用于人工核对，不作为运行时资源）
    h = render_html(svg, None, with_pet=True)
    hp = os.path.join(TMP, "preview.html")
    pp = os.path.join(TMP, "preview.png")
    with open(hp, "w", encoding="utf-8") as f:
        f.write(h)
    edge_render(hp, pp)
    print("预览图:", pp)

if __name__ == "__main__":
    main()
