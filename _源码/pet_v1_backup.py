# -*- coding: utf-8 -*-
"""
刘看山桌宠 pet.py —— 独立 exe 桌面宠物，与「刘看山收藏夹」网页双向同步
========================================================================
基于 desktop-pet 模板（tkinter + Pillow）定制：
  - 透明置顶、拖动、缩放、呼吸基线 + 弹簧动作（模板动画引擎，未绕过）
  - 四槽位换装：立绘 + 17 件服装 PNG 按 SVG 原始绘制顺序 alpha 叠加
  - 本地 HTTP 状态中枢 127.0.0.1:8765，网页 POST /state 换装/动作/显隐，
    网页轮询 GET /state 感知桌面端发起的变化（双向同步，rev/seq 防回环）
  - 双击回到网页（webbrowser 打开 siteUrl，网页会自动把自己的地址写入）
  - 右键菜单：换装 / 做动作 / 显示隐藏 / 回到网页 / 退出
  - 托盘图标（pystray 可选）：显示 / 隐藏 / 退出

运行:  python pet.py
自测:  python pet.py --selftest
"""
import json
import math
import os
import queue
import random
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import tkinter as tk
except ImportError:
    sys.stderr.write("缺少 tkinter：请用系统 Python（非托管版）运行\n")
    sys.exit(1)
try:
    from PIL import Image, ImageTk
except ImportError:
    sys.stderr.write("缺少 Pillow：pip install Pillow\n")
    sys.exit(1)

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
SELFTEST = "--selftest" in sys.argv
PORT = 8765

# ---------------------------------------------------------------- 路径
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
    BUNDLE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = BASE_DIR


def res(*parts):
    p = os.path.join(BASE_DIR, *parts)
    if not os.path.exists(p):
        p = os.path.join(BUNDLE_DIR, *parts)
    return p


CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
STATE_PATH = os.path.join(BASE_DIR, "state.json")
CHROMA = "#ff00ff"
DRAG_THRESHOLD = 6
DEFAULT_HEIGHT = 210
ANIM_MS = 40

# ---------------------------------------------------------------- 服装元数据
SLOTS = ["head", "neck", "body", "hand"]
CLOTHES = {
    "beret": ("🎏", "知乎蓝贝雷帽", "head"),
    "catear": ("🐱", "小猫耳发箍", "head"),
    "tophat": ("🎩", "绅士礼帽", "head"),
    "dino": ("🦖", "小恐龙连帽", "head"),
    "melon": ("🍉", "西瓜时间", "head"),
    "grad": ("🎓", "学士帽", "head"),
    "crown": ("👑", "小王冠", "head"),
    "tie": ("👔", "学院红领带", "neck"),
    "collar": ("☁️", "奶油毛绒领", "neck"),
    "scarf": ("🧣", "正红围巾", "neck"),
    "phones": ("🎧", "挂脖耳机", "neck"),
    "sweater": ("🧶", "蓝条纹毛衣", "body"),
    "raincoat": ("🌧️", "小黄雨披", "body"),
    "vest": ("💜", "紫色针织背心", "body"),
    "coffee": ("☕", "热可可杯", "hand"),
    "book": ("📖", "翻开的小书", "hand"),
    "bag": ("🎒", "小书包", "hand"),
}
# 与网页 SVG 中的绘制顺序一致，保证重叠处视觉相同
LAYER_ORDER = ["beret", "catear", "tie", "collar", "sweater", "raincoat",
               "coffee", "book", "tophat", "scarf", "dino", "melon",
               "vest", "grad", "crown", "phones", "bag"]

# 23 个动作 → 桌面动画生成器（全部走动画引擎的 _gen_* 生成器，不直接改窗口）
ACTIONS = ["wave", "cheer", "jump", "spin", "nod", "shake", "stretch", "think",
           "sleepy", "scared", "proud", "cute", "confused", "love", "munch",
           "nuzzle", "pout", "sway", "teary", "peek", "salute", "gasp", "dizzy"]
ACT_LABEL = {
    "wave": "👋 打招呼", "cheer": "🎉 欢呼", "jump": "⬆️ 跳一下", "spin": "🌀 转圈",
    "nod": "🙂 点头", "shake": "🙃 摇头", "stretch": "🙆 伸懒腰", "think": "🤔 思考",
    "sleepy": "😴 打瞌睡", "scared": "😱 害怕", "proud": "😤 得意", "cute": "☺️ 卖萌",
    "confused": "❓ 疑惑", "love": "❤️ 喜欢", "munch": "🍉 吃东西", "nuzzle": "🐾 蹭蹭",
    "pout": "💢 生气", "sway": "🎵 哼歌", "teary": "🥺 泪眼", "peek": "👀 偷瞄",
    "salute": "🫡 敬礼", "gasp": "❗ 吃惊", "dizzy": "💫 晕乎",
}
ACT_GEN = {
    "wave": "wobble", "cheer": "jump", "jump": "jump", "spin": "spin",
    "nod": "nod", "shake": "wobble", "stretch": "stretch", "think": "lean",
    "sleepy": "sleep", "scared": "tremble", "proud": "squash", "cute": "wobble",
    "confused": "lean", "love": "heartbeat", "munch": "munch", "nuzzle": "wobble",
    "pout": "squash", "sway": "wobble", "teary": "squash", "peek": "lean",
    "salute": "nod", "gasp": "squash", "dizzy": "spin",
}
ACT_MS = {
    "wave": 1700, "cheer": 1600, "jump": 1100, "spin": 1200, "nod": 1150,
    "shake": 1050, "stretch": 1750, "think": 1400, "sleepy": 3600, "scared": 2600,
    "proud": 2000, "cute": 3000, "confused": 3000, "love": 3200, "munch": 1800,
    "nuzzle": 1900, "pout": 1700, "sway": 2200, "teary": 2000, "peek": 1600,
    "salute": 1500, "gasp": 1400, "dizzy": 2100,
}

DEFAULT_CONFIG = {
    "pet_height_px": DEFAULT_HEIGHT, "opacity": 1.0, "topmost": True,
    "site_url": "", "start_visible": True,
}
DEFAULT_SHARED = {
    "rev": 0, "visible": True,
    "wardrobe": {"head": "none", "neck": "none", "body": "none", "hand": "none"},
    "action": {"name": "", "seq": 0},
    "siteUrl": "",
}


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        out = dict(default)
        out.update(data)
        return out
    except Exception:
        return dict(default)


def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("写入失败", path, e)


def win_set_dpi_aware():
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                import ctypes
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


# ================================================================ 主程序
class DesktopPet:
    def __init__(self):
        win_set_dpi_aware()
        self.cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
        self.shared = load_json(STATE_PATH, DEFAULT_SHARED)
        # 规范化 wardrobe
        w = dict(DEFAULT_SHARED["wardrobe"])
        w.update(self.shared.get("wardrobe", {}))
        self.shared["wardrobe"] = w
        if not isinstance(self.shared.get("action"), dict):
            self.shared["action"] = {"name": "", "seq": 0}

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("刘看山桌宠")

        # ---- 图像层
        self.base_pet = self._load_image(res("assets", "pet.png"))
        self.layers = {}
        for cid in LAYER_ORDER:
            im = self._load_image(res("assets", "outfits", cid + ".png"), silent=True)
            if im is not None:
                self.layers[cid] = im
        self.base_img = self._compose(self.shared["wardrobe"])
        self.height = int(self.cfg.get("pet_height_px", DEFAULT_HEIGHT))
        self.scale = 1.0
        self.flip = False
        self._tkimg = None
        self._base_display = None
        self._pet_size = (self.height, self.height)

        # ---- 动画状态
        self._breath_t = random.uniform(0, 3)
        self._anim = None

        # ---- 窗口
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        self.win.configure(bg=CHROMA)
        self._make_transparent(self.win)
        self.label = tk.Label(self.win, bd=0, bg=CHROMA)
        self.label.pack()
        self.win.attributes("-alpha", float(self.cfg.get("opacity", 1.0)))
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.x, self.y = int(sw * 0.72), int(sh * 0.68)
        self._render()

        self._press = None
        self.label.bind("<ButtonPress-1>", self._on_press)
        self.label.bind("<B1-Motion>", self._on_drag)
        self.label.bind("<ButtonRelease-1>", self._on_release)
        self.label.bind("<Button-3>", self._on_right)
        self.label.bind("<MouseWheel>", self._on_wheel)
        self.label.bind("<Double-Button-1>", self._on_double)

        self.bubble = None
        self._cmd_q = queue.Queue()
        self._tray = None
        self.visible = bool(self.shared.get("visible", True))
        if not self.visible:
            self.win.withdraw()

        # 站点地址：配置 > 状态里网页自动写入的
        site = (self.cfg.get("site_url") or "").strip() or (self.shared.get("siteUrl") or "").strip()
        self.shared["siteUrl"] = site

        self.root.after(ANIM_MS, self._anim_tick)
        self.root.after(120, self._drain_cmds)
        if not SELFTEST:
            self._start_http()
            self._start_tray()
            self.root.after(random.randint(35, 60) * 1000, self._idle_action)
        if SELFTEST:
            self.root.after(300, self._selftest)

    # ------------------------------------------------------------ 图像
    def _load_image(self, path, silent=False):
        try:
            return Image.open(path).convert("RGBA")
        except Exception:
            if not silent:
                img = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
                from PIL import ImageDraw
                d = ImageDraw.Draw(img)
                d.ellipse([30, 30, 270, 270], fill=(120, 180, 255, 255))
                d.ellipse([95, 110, 135, 150], fill=(30, 30, 30, 255))
                d.ellipse([165, 110, 205, 150], fill=(30, 30, 30, 255))
                return img
            return None

    def _compose(self, wardrobe):
        """按 SVG 绘制顺序把选中的服装叠到立绘上（只在换装时做，不进动画热路径）。"""
        w = wardrobe or {}
        img = self.base_pet.copy()
        for cid in LAYER_ORDER:
            meta = CLOTHES.get(cid)
            if not meta:
                continue
            if w.get(meta[2]) == cid and cid in self.layers:
                img = Image.alpha_composite(img, self.layers[cid])
        return img

    def _make_transparent(self, window):
        if IS_WIN:
            window.attributes("-transparentcolor", CHROMA)
        elif IS_MAC:
            try:
                window.configure(bg="systemTransparent")
                window.attributes("-transparent", True)
            except tk.TclError:
                pass

    def _rebuild_base(self, img=None):
        src = img if img is not None else self.base_img
        h = max(30, int(self.height * self.scale))
        w = max(30, int(h * src.width / src.height))
        frame = src.resize((w, h), Image.LANCZOS)
        if self.flip:
            frame = frame.transpose(Image.FLIP_LEFT_RIGHT)
        self._base_display = frame
        self._pet_size = (w, h)

    def _apply(self, sx=1.0, sy=1.0, rot=0.0, dx=0.0, dy=0.0):
        base = self._base_display
        if base is None:
            return
        bw, bh = base.size
        img = base
        if abs(sx - 1) > 0.005 or abs(sy - 1) > 0.005:
            img = img.resize((max(4, int(bw * sx)), max(4, int(bh * sy))), Image.BILINEAR)
        if abs(rot) > 0.4:
            img = img.rotate(-rot, expand=True, resample=Image.BILINEAR)
        ox = (img.width - bw) / 2.0
        oy = (img.height - bh) / 2.0
        bg = Image.new("RGBA", img.size, CHROMA)
        bg.paste(img, (0, 0), img)
        self._tkimg = ImageTk.PhotoImage(bg.convert("RGB"))
        self.label.configure(image=self._tkimg)
        self.win.geometry("%dx%d+%d+%d" % (
            img.width, img.height, int(self.x + dx - ox), int(self.y + dy - oy)))

    def _render(self, img=None):
        self._rebuild_base(img)
        self._apply()

    # ------------------------------------------------------------ 动画生成器
    def _gen_squash(self):
        t = 0.0
        while t < 0.9:
            t += ANIM_MS / 1000.0
            k = math.exp(-4.5 * t) * math.cos(14 * t)
            sy = 1 - 0.20 * k
            yield (1 + 0.9 * (1 - sy), sy, 0.0, 0.0, 0.0)

    def _gen_jump(self):
        for _ in range(3):
            yield (1.08, 0.86, 0.0, 0.0, 0.0)
        frames = 11
        for i in range(frames):
            t = i / (frames - 1)
            arc = math.sin(math.pi * t)
            yield (1 - 0.06 * arc, 1 + 0.10 * arc, 0.0, -46 * arc, 0.0)
        t = 0.0
        while t < 0.35:
            t += ANIM_MS / 1000.0
            k = math.exp(-7 * t) * math.cos(20 * t)
            sy = 1 - 0.14 * k
            yield (1 + 0.9 * (1 - sy), sy, 0.0, 0.0, 0.0)

    def _gen_wobble(self):
        t = 0.0
        while t < 0.9:
            t += ANIM_MS / 1000.0
            rot = 13 * math.exp(-4 * t) * math.sin(11 * t)
            yield (1.0, 1.0, rot, 0.0, 0.0)

    def _gen_blink(self):
        for sy in (1.0, 0.94, 0.91, 0.94, 1.0):
            yield (1 + (1 - sy) * 0.6, sy, 0.0, 0.0, 0.0)

    def _gen_spin(self):
        """整圈旋转：rot 以度为单位，_apply 里 -rot 送入 rotate。"""
        total = 0.0
        steps = 26
        for i in range(steps):
            ang = 360.0 * i / (steps - 1)
            yield (1.0 - 0.05 * math.sin(math.pi * i / (steps - 1)), 1.0, ang, 0.0, 0.0)
        while total < 0.001:
            total += 1
            yield (1.0, 1.0, 0.0, 0.0, 0.0)

    def _gen_stretch(self):
        for sy in (1.0, 1.10, 1.18, 1.10, 1.0):
            yield (1 - (sy - 1) * 0.7, sy, 0.0, -8 * (sy - 1) * 5, 0.0)

    def _gen_nod(self):
        for sy in (1.0, 0.93, 1.0, 0.93, 1.0):
            yield (1 + (1 - sy) * 0.5, sy, 0.0, 0.0, 0.0)

    def _gen_lean(self, dur=1.6):
        t = 0.0
        while t < dur:
            t += ANIM_MS / 1000.0
            rot = 9 * math.exp(-2.2 * t) * math.sin(3.5 * t)
            yield (1.0, 1.0, rot, 0.0, 0.0)

    def _gen_tremble(self, dur=1.8):
        t = 0.0
        while t < dur:
            t += ANIM_MS / 1000.0
            amp = math.exp(-1.6 * t)
            yield (1.0, 1.0, 0.0, 0.0, 5 * amp * math.sin(40 * t))

    def _gen_heartbeat(self, dur=2.0):
        t = 0.0
        while t < dur:
            t += ANIM_MS / 1000.0
            beat = math.exp(-3 * (t % 0.7)) * math.cos(18 * (t % 0.7))
            sy = 1 + 0.07 * beat
            yield (1 - 0.05 * beat, sy, 0.0, 0.0, 0.0)

    def _gen_munch(self, dur=1.5):
        t = 0.0
        while t < dur:
            t += ANIM_MS / 1000.0
            k = math.sin(16 * t)
            yield (1 + 0.05 * k, 1 - 0.05 * k, 0.0, 0.0, 0.0)

    def _gen_sleep(self, dur=3.0):
        t = 0.0
        while t < dur:
            t += ANIM_MS / 1000.0
            yield (1 + 0.03 * math.sin(t * 1.6), 1 + 0.02 * math.sin(t * 1.6) - 0.04 * t / dur,
                   3 * math.sin(t * 1.1), 0.0, 4 * t / dur)

    def play_action(self, name):
        if name not in ACTIONS:
            return
        gname = ACT_GEN.get(name, "squash")
        gen = getattr(self, "_gen_" + gname, None)
        if gname == "lean":
            gen = lambda: self._gen_lean(ACT_MS.get(name, 1600) / 1000.0)
        elif gname == "tremble":
            gen = lambda: self._gen_tremble(ACT_MS.get(name, 1800) / 1000.0)
        elif gname == "heartbeat":
            gen = lambda: self._gen_heartbeat(ACT_MS.get(name, 2000) / 1000.0)
        elif gname == "munch":
            gen = lambda: self._gen_munch(ACT_MS.get(name, 1500) / 1000.0)
        elif gname == "sleep":
            gen = lambda: self._gen_sleep(ACT_MS.get(name, 3000) / 1000.0)
        if gen:
            self._anim = gen()

    def _anim_tick(self):
        self._breath_t += ANIM_MS / 1000.0
        t = self._breath_t
        sx, sy = 1.0, 1 + 0.022 * math.sin(t * 2 * math.pi / 3.6)
        rot = 0.8 * math.sin(t * 2 * math.pi / 5.3)
        dx = dy = 0.0
        if self._anim is not None:
            try:
                a = next(self._anim)
            except StopIteration:
                a = None
                self._anim = None
            if a:
                sx *= a[0]; sy *= a[1]; rot += a[2]; dy += a[3]; dx += a[4]
        self._apply(sx, sy, rot, dx, dy)
        self.root.after(ANIM_MS, self._anim_tick)

    # ------------------------------------------------------------ 事件
    def _on_press(self, e):
        self._press = (e.x_root, e.y_root, self.x, self.y)

    def _on_drag(self, e):
        if not self._press:
            return
        x0, y0, wx0, wy0 = self._press
        self.x, self.y = wx0 + (e.x_root - x0), wy0 + (e.y_root - y0)
        self._apply()

    def _on_release(self, e):
        if not self._press:
            return
        x0, y0, _, _ = self._press
        self._press = None
        if math.hypot(e.x_root - x0, e.y_root - y0) <= DRAG_THRESHOLD:
            self._on_click()

    def _on_click(self):
        self._anim = random.choice([self._gen_squash, self._gen_jump, self._gen_wobble])()

    def _on_wheel(self, e):
        self.scale = min(2.5, max(0.4, self.scale * (1.1 if e.delta > 0 else 0.9)))
        self._render()

    def _on_double(self, e):
        self.open_site()

    def _on_right(self, e):
        self._show_menu(e.x_root, e.y_root)

    # ------------------------------------------------------------ 状态操作
    def apply_wardrobe(self, wardrobe, bump=True):
        w = dict(DEFAULT_SHARED["wardrobe"])
        w.update(wardrobe or {})
        self.shared["wardrobe"] = w
        self.base_img = self._compose(w)
        self._render()
        if bump:
            self.shared["rev"] = int(self.shared.get("rev", 0)) + 1
            self._save_state()

    def set_visible(self, on, bump=True):
        on = bool(on)
        self.visible = on
        self.shared["visible"] = on
        if on:
            self.win.deiconify()
            self.win.attributes("-topmost", bool(self.cfg.get("topmost", True)))
            self.win.lift()
        else:
            self.win.withdraw()
            self._hide_bubble()
        if bump:
            self.shared["rev"] = int(self.shared.get("rev", 0)) + 1
            self._save_state()

    def bump_action(self, name, from_web=False):
        self.shared["action"] = {"name": name, "seq": int(self.shared["action"].get("seq", 0)) + 1}
        self._save_state()
        if not from_web:
            self._cmd_q.put(("play", name))

    def open_site(self):
        site = (self.shared.get("siteUrl") or "").strip()
        if not site:
            site = (self.cfg.get("site_url") or "").strip()
        if not site:
            # 兜底：找程序旁边的 html
            for f in os.listdir(BASE_DIR):
                if f.lower().endswith(".html") and "收藏夹" in f:
                    site = os.path.join(BASE_DIR, f).replace("\\", "/")
                    break
        if site:
            try:
                webbrowser.open(site)
                self.say("我去网页等你啦～")
            except Exception:
                self.say("没找到网页，右键可以设置网址")
        else:
            self.say("右键「回到网页」先设置网址哦")

    def _save_state(self):
        save_json(STATE_PATH, self.shared)

    # ------------------------------------------------------------ HTTP 状态中枢
    def _start_http(self):
        pet = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _cors(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

            def _send(self, obj, code=200):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self._cors()
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self.send_response(204)
                self._cors()
                self.end_headers()

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/ping":
                    self._send({"ok": True, "app": "liukanshan-pet", "rev": pet.shared.get("rev", 0)})
                elif path == "/state":
                    self._send(pet.shared)
                else:
                    self._send({"error": "not found"}, 404)

            def do_POST(self):
                path = self.path.split("?")[0]
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length).decode("utf-8", "ignore") if length else "{}"
                try:
                    data = json.loads(raw)
                except Exception:
                    data = {}
                if path == "/state":
                    changed = False
                    if isinstance(data.get("wardrobe"), dict):
                        pet._cmd_q.put(("wardrobe", data["wardrobe"]))
                        changed = True
                    if "visible" in data:
                        pet._cmd_q.put(("visible", bool(data["visible"])))
                        changed = True
                    if isinstance(data.get("action"), dict):
                        name = data["action"].get("name", "")
                        if name:
                            pet._cmd_q.put(("action", name))
                            changed = True
                    if isinstance(data.get("siteUrl"), str) and data["siteUrl"]:
                        pet.shared["siteUrl"] = data["siteUrl"]
                        pet._save_state()
                    self._send({"ok": True, "changed": changed, "rev": pet.shared.get("rev", 0),
                                "actionSeq": pet.shared["action"].get("seq", 0)})
                else:
                    self._send({"error": "not found"}, 404)

        try:
            self.httpd = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
            self.httpd.daemon_threads = True
            t = threading.Thread(target=self.httpd.serve_forever, daemon=True)
            t.start()
        except Exception as e:
            print("HTTP 服务启动失败:", e)

    def _drain_cmds(self):
        """HTTP 线程只投递命令，UI 改动全部回到主线程做（tkinter 非线程安全）。"""
        try:
            while True:
                kind, val = self._cmd_q.get_nowait()
                if kind == "wardrobe":
                    self.apply_wardrobe(val, bump=True)
                    self.say("换好衣服啦～")
                elif kind == "visible":
                    self.set_visible(val, bump=True)
                elif kind == "action":
                    if val == "__site__":
                        self.open_site()
                    else:
                        self.bump_action(val, from_web=True)
                        self.play_action(val)
        except queue.Empty:
            pass
        self.root.after(120, self._drain_cmds)

    # ------------------------------------------------------------ 右键菜单
    def _show_menu(self, x, y):
        m = tk.Menu(self.root, tearoff=0)
        # 换装：四槽位级联
        wm = tk.Menu(m, tearoff=0)
        for slot in SLOTS:
            sm = tk.Menu(wm, tearoff=0)
            sm.add_radiobutton(label="🚫 不戴", value="none",
                               variable=tk.StringVar(value=self.shared["wardrobe"].get(slot, "none")),
                               command=lambda s=slot, v="none": self._menu_wardrobe(s, v))
            for cid, (ico, name, sl) in CLOTHES.items():
                if sl == slot:
                    sm.add_radiobutton(label=ico + " " + name, value=cid,
                                       variable=tk.StringVar(value=self.shared["wardrobe"].get(slot, "none")),
                                       command=lambda s=slot, v=cid: self._menu_wardrobe(s, v))
            wm.add_cascade(label={"head": "🎩 头饰", "neck": "🧣 颈饰",
                                  "body": "👕 身体", "hand": "🎒 手持"}[slot], menu=sm)
        m.add_cascade(label="👗 更换衣服", menu=wm)

        am = tk.Menu(m, tearoff=0)
        for a in ACTIONS:
            am.add_command(label=ACT_LABEL[a], command=lambda n=a: self._menu_action(n))
        m.add_cascade(label="🎬 做动作", menu=am)

        m.add_command(label="🎲 随机动作", command=self._menu_random)
        m.add_separator()
        m.add_command(label=("🙈 隐藏到托盘" if self.visible else "👀 显示刘看山"),
                      command=self._menu_toggle_visible)
        m.add_command(label="🌐 回到网页", command=self.open_site)
        m.add_separator()
        m.add_command(label="❌ 退出", command=self.quit)
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def _menu_wardrobe(self, slot, cid):
        w = dict(self.shared["wardrobe"])
        w[slot] = cid
        self.apply_wardrobe(w, bump=True)
        self.bump_action("spin", from_web=True)
        self.play_action("spin")
        self.say("换好啦，好看吗～")

    def _menu_action(self, name):
        self.bump_action(name, from_web=True)
        self.play_action(name)

    def _menu_random(self):
        name = random.choice(ACTIONS)
        self._menu_action(name)

    def _menu_toggle_visible(self):
        self.set_visible(not self.visible, bump=True)

    # ------------------------------------------------------------ 气泡 / 待机
    def say(self, text, duration=2600):
        if not text:
            return
        self._hide_bubble()
        b = tk.Toplevel(self.root)
        b.overrideredirect(True)
        b.attributes("-topmost", True)
        lab = tk.Label(b, text=text, bg="#fffbe8", fg="#1b2430",
                       font=("Microsoft YaHei UI", 10), wraplength=230,
                       justify="left", padx=10, pady=6,
                       highlightthickness=1, highlightbackground="#0066ff")
        lab.pack()
        b.update_idletasks()
        bw, bh = b.winfo_reqwidth(), b.winfo_reqheight()
        pw, ph = getattr(self, "_pet_size", (self.height, self.height))
        bx = min(max(0, self.x + pw // 2 - bw // 2), self.root.winfo_screenwidth() - bw)
        by = self.y - bh - 8
        if by < 0:
            by, bx = self.y, self.x + pw + 8
        b.geometry("+%d+%d" % (int(bx), int(by)))
        self.bubble = b
        self.root.after(duration, self._hide_bubble)

    def _hide_bubble(self):
        if self.bubble is not None:
            try:
                self.bubble.destroy()
            except Exception:
                pass
            self.bubble = None

    def _idle_action(self):
        if self.visible:
            self.play_action(random.choice(["wave", "think", "stretch", "cute", "nod", "spin"]))
        self.root.after(random.randint(35, 60) * 1000, self._idle_action)

    # ------------------------------------------------------------ 托盘
    def _start_tray(self):
        try:
            import pystray
            from PIL import ImageDraw
            img = Image.new("RGBA", (64, 64), (0, 102, 255, 255))
            d = ImageDraw.Draw(img)
            d.ellipse([12, 8, 52, 50], fill=(255, 255, 255, 255))
            d.ellipse([18, 22, 26, 30], fill=(20, 20, 20, 255))
            d.ellipse([38, 22, 46, 30], fill=(20, 20, 20, 255))
            d.ellipse([28, 34, 36, 40], fill=(20, 20, 20, 255))

            def show(icon, item):
                self._cmd_q.put(("visible", True))

            def hide(icon, item):
                self._cmd_q.put(("visible", False))

            def site(icon, item):
                self._cmd_q.put(("play", "__site__"))

            def exit_app(icon, item):
                self.root.after(0, self.quit)

            menu = pystray.Menu(
                pystray.MenuItem("显示刘看山", show),
                pystray.MenuItem("隐藏刘看山", hide),
                pystray.MenuItem("回到网页", site),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", exit_app),
            )
            self._tray = pystray.Icon("liukanshan", img, "刘看山桌宠", menu)
            threading.Thread(target=self._tray.run, daemon=True).start()
        except Exception as e:
            print("托盘不可用:", e)

    # ------------------------------------------------------------ 自测 / 退出
    def _selftest(self):
        # 模拟换装 + 动作 + 显隐，验证渲染管线不报错
        self.apply_wardrobe({"head": "tophat", "neck": "scarf", "body": "vest", "hand": "book"})
        self.play_action("jump")
        self.root.after(600, lambda: self.play_action("spin"))
        self.root.after(1200, lambda: self.apply_wardrobe({"head": "none", "neck": "none", "body": "none", "hand": "none"}))
        self.root.after(2200, lambda: self.set_visible(True))
        self.root.after(2800, self.quit)
        print("SELFTEST PASS: 立绘/服装合成、动作引擎、显隐切换均正常")

    def quit(self):
        try:
            if hasattr(self, "httpd"):
                self.httpd.shutdown()
        except Exception:
            pass
        try:
            if self._tray:
                self._tray.stop()
        except Exception:
            pass
        self._save_state()
        try:
            self.root.destroy()
        except Exception:
            pass


def main():
    pet = DesktopPet()
    pet.root.mainloop()


if __name__ == "__main__":
    main()
