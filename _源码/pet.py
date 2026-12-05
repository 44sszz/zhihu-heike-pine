# -*- coding: utf-8 -*-
"""
刘看山桌宠 pet.py —— 独立 exe 桌面宠物，与「刘看山收藏夹」网页双向同步
========================================================================
v2（视觉对齐网页版）：
  - 透明置顶、拖动、缩放、呼吸基线 + 弹簧动作（模板动画引擎，未绕过）
  - 四槽位换装：立绘 + 17 件服装 PNG 按 SVG 原始绘制顺序 alpha 叠加
  - 本地 HTTP 状态中枢 127.0.0.1:8765，网页 POST /state 换装/动作/显隐，
    网页轮询 GET /state 感知桌面端发起的变化（双向同步，rev/seq 防回环）
  - 双击回到网页；右键自绘网页风格卡片菜单（圆角/网格/选中态）
  - 动作特效与网页一致：脸部贴饰（问号/Z/惊叹/星星/爱心/腮红）+ 彩带爆发
  - 鼠标悬停腮红（网页 .shy 行为）：渐显 + 飘小爱心，移开渐隐
  - 托盘图标（pystray 可选）

运行:  python pet.py
自测:  python pet.py --selftest
"""
import ctypes
import ctypes.wintypes
import json
import math
import os
import queue
import random
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 网页原样数据：6 种性格的台词表、23 个动作的默认文案
from persona_data import PERSONAS, PERSONA_LINES, ACT_DEFAULT, POKE_DEFAULT
# 网页 CSS 关键帧的桌面复刻（Q 弹动画）
import pet_animate as AN
# 聊天气泡：PIL 抗锯齿绘制 + 分层窗口逐像素透明
import pet_bubble as BB

try:
    import tkinter as tk
except ImportError:
    sys.stderr.write("缺少 tkinter：请用系统 Python（非托管版）运行\n")
    sys.exit(1)
try:
    from PIL import Image, ImageTk, ImageDraw, ImageFont, ImageFilter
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
CHROMA_RGB = (255, 0, 255)
CANVAS_HEADROOM = 1.32   # 画布相对"刚好够用"的余量：缩放时少改窗口尺寸，避免闪黑
DRAG_THRESHOLD = 6
DEFAULT_HEIGHT = 240
ANIM_MS = 22          # 约 45fps：固定画布后每帧开销小，帧率再提一档更顺
BUBBLE_GAP = 14       # 气泡尾巴尖与「看得见的头顶」之间的留白（逻辑像素，随缩放走）
# 边缘二值化查找表：alpha < 100 判为全透明，其余全不透明。
# 走 point(LUT) 的 C 实现，比 point(lambda) 逐像素回调快一个量级。
ALPHA_LUT = [255 if v >= 100 else 0 for v in range(256)]

# 系统字体（Windows 必备，打包不依赖字体文件）
def _font_path(names):
    base = "C:/Windows/Fonts/"
    for n in names:
        p = base + n
        if os.path.exists(p):
            return p
    return None

FONT_EMOJI = _font_path(["seguiemj.ttf"])           # 彩色 emoji
FONT_CJK = _font_path(["msyh.ttc", "simhei.ttf"])    # 中文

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
# 菜单网格用的 2 字简称（网页 OUTFITS.short）
CLOTHES_SHORT = {
    "beret": "贝雷", "catear": "猫耳", "tophat": "礼帽", "dino": "恐龙",
    "melon": "西瓜", "grad": "学士", "crown": "王冠", "tie": "领带",
    "collar": "绒领", "scarf": "围巾", "phones": "耳机", "sweater": "毛衣",
    "raincoat": "雨披", "vest": "背心", "coffee": "可可", "book": "小书", "bag": "书包",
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

# ---- 脸部贴饰：与网页 #mascot act-* / mood 的定位、颜色一致（坐标是 viewBox 百分比）
# (emoji/字符, left%, top%, 字号px, 缓存键)
DECO = {
    "think":    [("…", 78, 6, 18, "dots"), ("❔", 50, 2.5, 15, "q")],
    "sleepy":   [("Z", 52, 4, 16, "Z"), ("z", 62, -1, 12, "z")],
    "scared":   [("❗", 47, 2, 20, "bang"), ("💧", 57, 26, 17, "sweat")],
    "confused": [("❓", 50, 2.5, 20, "q")],
    "cute":     [("⭐", 18, 22, 15, "pinkstar")],
    "love":     [("❤", 15, 24, 18, "heart"), ("❤", 58, 20, 14, "heart")],
    "proud":    [("⭐", 34, 1.5, 19, "goldstar")],
    "gasp":     [("❗", 50, 2, 20, "bang")],
    "dizzy":    [("💫", 30, 4, 18, "dizzy"), ("💫", 62, 2, 14, "dizzy")],
    "shy":      [("❤", 13, 17, 15, "heart2"), ("❤", 5.5, 10, 12, "heart2")],
}
# 彩带爆发：与网页 burstFx 一致
BURST = {
    "cheer": {"glyphs": ["🎉", "✨", "⭐", "🎊", "💫", "🌟"], "n": 12},
    "light": {"glyphs": ["✨", "💫", "⭐"], "n": 6},
}

DEFAULT_CONFIG = {
    "pet_height_px": DEFAULT_HEIGHT, "opacity": 1.0, "topmost": True,
    "site_url": "", "start_visible": True,
}
DEFAULT_SHARED = {
    "rev": 0, "visible": True,
    "wardrobe": {"head": "none", "neck": "none", "body": "none", "hand": "none"},
    "action": {"name": "", "seq": 0},
    "persona": "default",   # 与网页 cfg.persona 同步（性格只改语气，不改判断）
    "siteUrl": "",
    "focusSeq": 0,          # 双击刘看山 → 让已打开的网页自己冒到前面
}

PERSONA_IDS = [p["id"] for p in PERSONAS]
PERSONA_SHORT = {"default": "暖心", "tsundere": "傲娇", "snarky": "毒舌",
                 "officer": "副官", "coach": "教官", "foxelder": "老狐"}


def pl(key, fallback, persona="default"):
    """与网页 pl() 同语义：取当前性格台词，缺条目回落到原版文案。"""
    table = PERSONA_LINES.get(persona) or {}
    s = table.get(key, fallback)
    if isinstance(s, list):
        s = random.choice(s) if s else fallback
    return s if isinstance(s, str) and s else (fallback if isinstance(fallback, str) else "")


def act_text(name, persona="default"):
    return pl("act." + name, ACT_DEFAULT.get(name, ""), persona)


def poke_text(part, persona="default"):
    return pl("poke." + part, random.choice(POKE_DEFAULT.get(part, [""])), persona)


def persona_meta(pid):
    for p in PERSONAS:
        if p["id"] == pid:
            return p
    return PERSONAS[0]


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


def lerp(a, b, t):
    return a + (b - a) * t


# ---------------------------------------------------------------- 浏览器聚焦
# 常见浏览器窗口类名（Chrome 内核：Chrome/Edge/Brave/Vivaldi/Opera 通用）
BROWSER_CLASSES = {
    "Chrome_WidgetWin_1", "MozillaWindowClass", "ApplicationFrameWindow",
}


def _win32_prep():
    """统一声明 Win32 参数类型（64 位下句柄必须按 c_void_p 传，否则会被截断）。"""
    u = ctypes.windll.user32
    u.IsWindowVisible.argtypes = [ctypes.c_void_p]
    u.IsWindow.argtypes = [ctypes.c_void_p]
    u.IsIconic.argtypes = [ctypes.c_void_p]
    u.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    u.GetWindowTextLengthW.restype = ctypes.c_int
    u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    u.GetWindowThreadProcessId.restype = ctypes.c_ulong
    u.GetForegroundWindow.restype = ctypes.c_void_p
    u.GetForegroundWindow.argtypes = []
    u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    u.BringWindowToTop.argtypes = [ctypes.c_void_p]
    u.AttachThreadInput.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_bool]
    u.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_void_p]
    return u


def hwnd_class_title(hwnd):
    """返回 (窗口类名, 标题)；无效窗口返回 ("", "")。"""
    if not IS_WIN or not hwnd:
        return "", ""
    try:
        u = _win32_prep()
        if not u.IsWindow(hwnd):
            return "", ""
        c = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, c, 256)
        n = u.GetWindowTextLengthW(hwnd)
        t = ""
        if n > 0:
            b = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, b, n + 1)
            t = b.value
        return c.value, t
    except Exception:
        return "", ""


def is_browser_hwnd(hwnd):
    return hwnd_class_title(hwnd)[0] in BROWSER_CLASSES


def focus_hwnd(hwnd):
    """把指定窗口提到前台（最小化则还原）。成功返回 True。"""
    if not IS_WIN or not hwnd:
        return False
    try:
        u = _win32_prep()
        if not u.IsWindow(hwnd):
            return False
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)                      # SW_RESTORE
        fg = u.GetForegroundWindow()
        t_fg = u.GetWindowThreadProcessId(fg, None) if fg else 0
        t_tg = u.GetWindowThreadProcessId(hwnd, None)
        attached = False
        if t_fg and t_tg and t_fg != t_tg:
            u.AttachThreadInput(t_fg, t_tg, True)
            attached = True
        # 模拟一次 Alt 抬起，解除 Windows 的前台锁
        u.keybd_event(0x12, 0, 0, 0)
        u.keybd_event(0x12, 0, 0x0002, 0)
        u.SetForegroundWindow(hwnd)
        u.BringWindowToTop(hwnd)
        if attached:
            u.AttachThreadInput(t_fg, t_tg, False)
        return u.GetForegroundWindow() == hwnd
    except Exception as e:
        print("置前窗口失败:", e)
        return False


def find_browser_by_title(keywords):
    """按标题关键词找已打开的浏览器窗口，找不到返回 None。"""
    if not IS_WIN:
        return None
    try:
        u = _win32_prep()
        kws = [k for k in keywords if k]
        if not kws:
            return None
        my_pid = ctypes.windll.kernel32.GetCurrentProcessId()
        hits = []
        PROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def cb(hwnd, _):
            try:
                if not u.IsWindowVisible(hwnd):
                    return True
                pid = ctypes.c_ulong(0)
                u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value == my_pid:
                    return True
                cls, title = hwnd_class_title(hwnd)
                if cls in BROWSER_CLASSES and any(k in title for k in kws):
                    hits.append(hwnd)
            except Exception:
                pass
            return True

        u.EnumWindows(PROC(cb), 0)
        return hits[0] if hits else None
    except Exception:
        return None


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
        self.shared.setdefault("focusSeq", 0)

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
        self._alpha_lut = None       # 基准图的二值 alpha 掩膜（每帧复用，省一次全图运算）
        self._pet_size = (self.height, self.height)
        # 固定画布：窗口尺寸恒定，动画只在画布内合成，避免每帧改 geometry 导致黑框/掉帧
        self._canvas = None          # 固定尺寸 CHROMA 背景 RGBA 画布
        self._canvas_size = (0, 0)
        self._canvas_pad = (0, 0)    # 宠物在画布中的居中偏移
        self._win_geom = None        # 缓存窗口几何，避免重复调用 geometry
        self._alpha_hold = None      # 无闪缩放期间暂存的透明度
        self._canvas_ready = False   # 首帧几何落地前不做透明切换
        self._canvas_timer = None    # 闲置后回收过大画布
        self._move_timer = None      # 拖动时的合并搬运（after_idle 句柄）

        # ---- 动画状态（网页 CSS 关键帧驱动：呼吸 4.1s + 张望 11s）
        # 常驻微动与动作都按"真实经过时间"采样，帧耗时波动不会拖慢节奏
        self._idle_t0 = time.time()
        self._anim = None            # 当前动作：{"kf","t0","ms","loop"}
        # ---- 全局鼠标钩子（点击桌面别处关闭右键菜单）
        self._outside_clicks = queue.Queue()
        self._mouse_hook = None

        # ---- 特效状态
        self._emoji_cache = {}      # (key,size) -> RGBA Image
        self._blush_cache = {}
        self._particles = []
        self._shy = 0.0             # 当前腮红强度 0..1
        self._shy_target = 0.0
        self._deco = None           # 当前动作贴饰名
        self._deco_until = 0.0
        self._t0 = time.time()
        self._last_tick = time.time()

        # ---- 窗口
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self._topmost = bool(self.cfg.get("topmost", True))
        self.win.attributes("-topmost", self._topmost)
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
        self.label.bind("<Enter>", self._on_enter)
        self.label.bind("<Leave>", self._on_leave)

        self.bubble = None            # pet_bubble.BubbleWindow（首次说话时创建）
        self._bubble_text = None      # (文本, 语气)
        self._bubble_offset = (0, 0)  # 气泡相对宠物原点的偏移（拖动时照搬）
        self._bubble_timer = None
        self._bubble_rtimer = None    # 缩放后重排气泡的防抖定时器
        self.page_seen = 0.0          # 网页最后一次心跳时间（判断网页是否还开着）
        self.page_title = ""          # 网页标题（用于定位已打开的浏览器窗口）
        self.page_visible = False     # 网页当前是否在前台标签
        self.page_hwnd = 0            # 网页在前台时所在的浏览器窗口句柄
        self._menu_win = None
        self._menu_canvas = None
        self._menu_items = []
        self._menu_imgs = []
        self._menu_hl = None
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
        if img is not None:
            self.base_img = img
        src = self.base_img
        h = max(30, int(self.height * self.scale))
        w = max(30, int(round(h * src.width / src.height)))
        frame = src.resize((w, h), Image.LANCZOS)
        if self.flip:
            frame = frame.transpose(Image.FLIP_LEFT_RIGHT)
        self._base_display = frame
        self._pet_size = (w, h)
        # 二值 alpha 掩膜只跟基准图有关，这里算一次，动画帧直接复用
        self._alpha_lut = frame.getchannel("A").point(ALPHA_LUT)
        # 真正看得见的范围（服装会超出立绘本体的上/下沿）：
        # 气泡按这个「视觉头顶」来摆，戴高帽时才会自动抬高，而不是插进帽子里
        try:
            bb = frame.getchannel("A").point(lambda v: 255 if v > 40 else 0).getbbox()
        except Exception:
            bb = None
        self._vis_top = bb[1] if bb else 0
        self._vis_bottom = bb[3] if bb else frame.height
        self._blush_cache = {}   # 尺寸变了，腮红缓存失效
        # 固定画布：边长足够容纳旋转(expand)/放大/粒子飞出。
        # 画布做成"够用就好"的矩形（留旋转 8°、放大 1.18、跳跃的余量），并**多留 32% 余量**：
        # 缩放时大多数滚轮格数都落在余量里 → 窗口尺寸不变 → 不可能闪黑框；
        # 只有余量吃完（或缩得太小）才真正改一次窗口尺寸，且那次走透明切换，也看不见。
        need_w = int(w * 1.55) + 16
        need_h = int(h * 1.62) + 20
        cur = self._canvas_size
        if cur == (0, 0) or cur[0] < need_w or cur[1] < need_h:
            cw = int(need_w * CANVAS_HEADROOM) + 8
            ch = int(need_h * CANVAS_HEADROOM) + 8
            self._canvas_size = (cw, ch)
            self._canvas = Image.new("RGB", (cw, ch), CHROMA_RGB)  # RGB 画布，免每帧 convert
            self._win_geom = None    # 尺寸变了 → 下一次 _apply 走无闪切换
        else:
            cw, ch = cur
            # 缩小方向**不立刻**改窗口（否则来回缩放会反复改尺寸）：
            # 等手上没有滚动动作了再收一次，避免"放大缩小来回"时连续改窗口。
            if (cw > need_w * 1.55 or ch > need_h * 1.55) and self._canvas_timer is None:
                self._canvas_timer = self.root.after(900, self._shrink_canvas)
        self._canvas_pad = ((cw - w) // 2, (ch - h) // 2)

    def _shrink_canvas(self):
        """闲置后再把过大的画布收回来（尺寸变化走透明切换，用户看不到黑框）。"""
        self._canvas_timer = None
        if not self._pet_size or not self._canvas:
            return
        w, h = self._pet_size
        need_w = int(w * 1.55) + 16
        need_h = int(h * 1.62) + 20
        cw, ch = self._canvas_size
        if cw <= need_w * 1.55 and ch <= need_h * 1.55:
            return
        self._canvas_size = (int(need_w * CANVAS_HEADROOM) + 8, int(need_h * CANVAS_HEADROOM) + 8)
        self._canvas = Image.new("RGB", self._canvas_size, CHROMA_RGB)
        self._canvas_pad = ((self._canvas_size[0] - w) // 2, (self._canvas_size[1] - h) // 2)
        self._win_geom = None
        self._apply()

    # ------------------------------------------------------------ 特效资源
    def _emoji(self, key, text, size, color=None):
        """渲染一个 emoji/字符为 RGBA 小图，带缓存。"""
        ck = (key, size, color)
        if ck in self._emoji_cache:
            return self._emoji_cache[ck]
        f = None
        if FONT_EMOJI and any(ord(c) > 0x2000 for c in text):
            try:
                f = ImageFont.truetype(FONT_EMOJI, size)
            except Exception:
                f = None
        if f is None and FONT_CJK:
            try:
                f = ImageFont.truetype(FONT_CJK, size)
            except Exception:
                f = None
        # 估算尺寸
        pad = size + 8
        tmp = Image.new("RGBA", (pad * max(1, len(text)), pad * 2), (0, 0, 0, 0))
        d = ImageDraw.Draw(tmp)
        try:
            if f and FONT_EMOJI and any(ord(c) > 0x2000 for c in text):
                d.text((2, 2), text, font=f, embedded_color=True, fill=color or (255, 255, 255, 255))
            else:
                d.text((2, 2), text, font=f, fill=color or (255, 255, 255, 255))
        except Exception:
            pass
        bbox = tmp.getbbox()
        out = tmp.crop(bbox) if bbox else tmp.crop((0, 0, 1, 1))
        self._emoji_cache[ck] = out
        return out

    def _blush_img(self, w, h):
        """网页 .blush-l 的径向粉色渐变（双层：底层晕染 + 高光芯）。"""
        ck = (w, h)
        if ck in self._blush_cache:
            return self._blush_cache[ck]
        # 高分辨率生成后缩放到目标，保证小尺寸也平滑
        HW, HH = 120, 84
        img = Image.new("RGBA", (HW, HH), (0, 0, 0, 0))
        px = img.load()
        cx, cy = HW * 0.46, HH * 0.48
        for yy in range(HH):
            for xx in range(HW):
                dx = (xx - cx) / (HW * 0.5)
                dy = (yy - cy) / (HH * 0.5)
                dist = math.sqrt(dx * dx + dy * dy)
                if dist >= 0.84:
                    continue
                # 底层渐变
                if dist < 0.38:
                    a = 128
                elif dist < 0.66:
                    a = int(lerp(128, 38, (dist - 0.38) / 0.28))
                else:
                    a = int(lerp(38, 0, (dist - 0.66) / 0.18))
                # 高光芯（中心更浓一点）
                if dist < 0.30:
                    a = min(255, a + int(60 * (1 - dist / 0.30)))
                px[xx, yy] = (255, 116 + int(50 * dist), 142 + int(45 * dist), max(0, a))
        out = img.resize((max(2, w), max(2, h)), Image.LANCZOS)
        self._blush_cache[ck] = out
        return out

    def burst(self, kind):
        """喷彩带 / 星星，与网页 burstFx 一致。"""
        cfg = BURST.get(kind)
        if not cfg:
            return
        now = time.time()
        for _ in range(cfg["n"]):
            glyph = random.choice(cfg["glyphs"])
            size = random.randint(15, 25)
            self._particles.append({
                "img": self._emoji("fx" + glyph, glyph, size),
                "x": random.uniform(0.24, 0.78),
                "y": random.uniform(0.28, 0.56),
                "dx": random.uniform(-0.30, 0.30),
                "dy": random.uniform(-0.45, -0.12),
                "rot": 0.0,
                "vrot": random.uniform(-220, 220),
                "age": -random.uniform(0, 0.3),
                "life": 1.35,
            })

    def _overlay_effects(self, frame):
        """在 display 尺寸的 RGBA 帧上叠加腮红 + 贴饰 + 粒子（就地返回新图）。"""
        bw, bh = frame.size
        layer = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))

        # ---- 腮红（悬停 shy + 动作 cute/love）
        blush_strength = self._shy
        if self._deco in ("cute", "love"):
            blush_strength = max(blush_strength, 0.88)
        if blush_strength > 0.02:
            bw_blush = max(4, int(bw * 0.134))
            bh_blush = max(3, int(bh * 0.068))
            bl = self._blush_img(bw_blush, bh_blush).copy()
            a = bl.getchannel("A").point(lambda v: int(v * blush_strength))
            bl.putalpha(a)
            layer.alpha_composite(bl, (int(bw * 0.28), int(bh * 0.334)))

        # ---- 脸部贴饰
        now = time.time()
        decos = []
        if self._deco and now < self._deco_until:
            decos.extend(DECO.get(self._deco, []))
        if self._shy > 0.35:
            decos.extend(DECO["shy"])
        for glyph, left, top, size, key in decos:
            im = self._emoji(key, glyph, size)
            # 轻微上下浮动，避免死板
            float_y = 2.0 * math.sin(now * 3.0 + left)
            px = int(bw * left / 100.0)
            py = int(bh * top / 100.0 + float_y)
            im2 = im
            if self._shy > 0.02 and key in ("heart", "heart2"):
                cm = im.getchannel("A").point(lambda v: int(v * min(1.0, self._shy + 0.3)))
                im2 = im.copy(); im2.putalpha(cm)
            layer.alpha_composite(im2, (px, py))

        # ---- 粒子
        alive = []
        for p in self._particles:
            p["age"] += ANIM_MS / 1000.0
            if p["age"] > p["life"]:
                continue
            alive.append(p)
            if p["age"] < 0:
                continue
            t = p["age"] / p["life"]
            # 飞散：缓出
            e = 1 - (1 - t) * (1 - t)
            px = int((p["x"] + p["dx"] * e) * bw)
            py = int((p["y"] + p["dy"] * e) * bh)
            if px < -40 or px > bw + 40 or py < -40 or py > bh + 40:
                continue
            im = p["img"]
            # 透明度：0→1→0
            if t < 0.16:
                alpha = t / 0.16
            else:
                alpha = 1 - (t - 0.16) / 0.84
            alpha = max(0.0, min(1.0, alpha))
            sc = 0.5 + 0.65 * t
            if alpha < 0.05:
                continue
            cur = im
            if sc != 1.0:
                nw = max(2, int(im.width * sc)); nh = max(2, int(im.height * sc))
                cur = im.resize((nw, nh), Image.BILINEAR)
            if abs(p["rot"]) > 2:
                cur = cur.rotate(p["vrot"] * t, expand=True, resample=Image.BILINEAR)
            ca = cur.getchannel("A").point(lambda v: int(v * alpha))
            cur = cur.copy(); cur.putalpha(ca)
            layer.alpha_composite(cur, (px - cur.width // 2, py - cur.height // 2))
        self._particles = alive

        return Image.alpha_composite(frame, layer)

    def _apply(self, sx=1.0, sy=1.0, rot=0.0, dx=0.0, dy=0.0):
        base = self._base_display
        if base is None or self._canvas is None:
            return
        bw, bh = base.size
        cw, ch = self._canvas_size
        padx, pady = self._canvas_pad

        # 只在真正有特效时才做全尺寸合成（无特效时直接用 base，省一次大图操作）
        if self._particles or self._shy > 0.02 or (self._deco and time.time() < self._deco_until):
            src = self._overlay_effects(base)
        else:
            src = base

        # 缩放 / 旋转在宠物局部图像上做，不触碰窗口尺寸
        if abs(sx - 1) > 0.005 or abs(sy - 1) > 0.005:
            src = src.resize((max(4, int(bw * sx)), max(4, int(bh * sy))), Image.BILINEAR)
        if abs(rot) > 0.4:
            src = src.rotate(-rot, expand=True, resample=Image.BILINEAR)

        # 抗锯齿半透明边缘二值化，避免与洋红背景混合留下洋红描边
        # 用 256 项查找表走 PIL 的 C 路径：之前用 lambda 逐像素回调，
        # 一帧要跑 3 万次 Python 调用（约 1.4ms），拖动时这是最大的单笔开销
        if src is base and self._alpha_lut is not None:
            alpha = self._alpha_lut          # 同一张基准图，掩膜可以复用
        else:
            alpha = src.getchannel("A").point(ALPHA_LUT)
        # 把变换后的宠物贴进固定画布中央（含动画位移 dx/dy）
        px = int(padx + (bw - src.width) / 2.0 + dx)
        py = int(pady + (bh - src.height) / 2.0 + dy)
        self._canvas.paste(CHROMA_RGB, (0, 0, cw, ch))  # 清成洋红底
        self._canvas.paste(src, (px, py), alpha)

        self._tkimg = ImageTk.PhotoImage(self._canvas)
        self.label.configure(image=self._tkimg)

        # 窗口几何只在拖动/缩放导致基准位置变化时更新；动画帧不再改窗口尺寸 → 无黑框、不卡顿
        geom = (cw, ch, int(self.x - padx), int(self.y - pady))
        if geom != self._win_geom:
            self._apply_geom(geom)

    def _apply_geom(self, geom):
        """切换窗口几何。

        尺寸变了的时候不能直接 geometry()：分层窗口的新表面在被 Tk 重绘前会被系统画成
        一块黑色，于是放大/缩小（改窗口尺寸）时会闪黑框。做法是：先整窗透明 → 改尺寸并
        强制重绘 → 立刻恢复透明度。整个过程只有「新尺寸的宠物」，没有黑底。
        （拖窗/移动不改尺寸，走普通 geometry，不会触发任何闪烁。）
        """
        cw, ch, gx, gy = geom
        size_changed = self._win_geom is None or self._win_geom[:2] != (cw, ch)
        self._win_geom = geom
        sp = "%dx%d+%d+%d" % geom
        if not (size_changed and getattr(self, "visible", False) and self._canvas_ready):
            try:
                self.win.geometry(sp)
            except Exception:
                pass
            self._canvas_ready = True
            return
        a = self._alpha_hold if self._alpha_hold is not None else self._alpha_now()
        self._alpha_hold = a
        try:
            self.win.attributes("-alpha", 0.0)
            self.win.geometry(sp)
            self.win.update_idletasks()          # 让新尺寸 + 新画面立刻落地
        except Exception:
            pass
        finally:
            try:
                self.win.attributes("-alpha", a)
            except Exception:
                pass
            self._alpha_hold = None
        self._canvas_ready = True

    def _alpha_now(self):
        try:
            a = float(self.win.attributes("-alpha"))
        except Exception:
            return float(self.cfg.get("opacity", 1.0))
        # 若读到 0 且当前不是"切换中"，说明透明度被某次异常遗留成 0，回落到配置值
        if a < 0.05 and self._alpha_hold is None:
            return float(self.cfg.get("opacity", 1.0))
        return a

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

    def _infinite(self, name, frame_ms=ANIM_MS):
        """把一段关键帧无限循环（用于呼吸、张望这类常驻微动）。"""
        while True:
            for v in AN.iter_keyframes(name, frame_ms):
                yield v

    def play_action(self, name, speak=True):
        """播放动作：形变直接取网页 @keyframes，时长/循环照网页 ACT_META。"""
        if name not in ACTIONS:
            return
        kf = AN.ACT_KF.get(name)
        if kf:
            # 记录起始时刻，之后每帧按真实经过时间采样（节奏稳定、不随帧耗时漂移）
            self._anim = {
                "kf": kf,
                "t0": time.time(),
                "ms": ACT_MS.get(name),
                "loop": name in AN.LOOP_ACT,
            }
        else:  # 兜底：老生成器
            gname = ACT_GEN.get(name, "squash")
            gen = getattr(self, "_gen_" + gname, None)
            if gen:
                self._anim = gen()
        # 脸部贴饰（时长跟着动作一起加速，避免动作完了贴饰还挂着）
        if name in DECO:
            self._deco = name
            try:
                dur = AN.act_seconds(kf or name, ACT_MS.get(name))
            except Exception:
                dur = ACT_MS.get(name, 1600) / 1000.0
            self._deco_until = time.time() + dur
        else:
            self._deco = None
            self._deco_until = 0.0
        # 彩带爆发：与网页 playAct 的触发条件一致
        if name == "cheer":
            self.burst("cheer")
        elif name in ("jump", "proud", "love"):
            self.burst("light")
        # 台词随性格走（网页 pl("act.*") 的同一张表）
        if speak:
            self.say(act_text(name, self.shared.get("persona", "default")))

    def _anim_tick(self):
        t_begin = time.perf_counter()
        now = time.time()
        self._last_tick = now
        # 腮红平滑过渡（网页 2.1s 渐显 / .5s 渐隐）
        speed = 0.055 if self._shy_target > self._shy else 0.18
        self._shy += (self._shy_target - self._shy) * speed
        if abs(self._shy - self._shy_target) < 0.01:
            self._shy = self._shy_target

        # 常驻微动：网页 ks-breathe(4.1s) + ks-peek(11s)，按真实时间取相位
        t_idle = now - self._idle_t0
        b = AN.frame_at("breathe", t_idle, loop=True)
        p = AN.frame_at("peek", t_idle, loop=True)
        sx, sy = b[0], b[1]          # 呼吸的横向/纵向缩放
        rot = p[2]                   # 极缓慢的左右张望
        dx, dy = p[3], b[4]          # 呼吸的轻微上下浮动

        # 害羞时网页用 ks-shy 覆盖呼吸；这里按腮红强度平滑混合
        if self._shy > 0.01:
            sh = AN.frame_at("shy", now, loop=True)
            a = self._shy
            sx = sx * (1 - a) + sh[0] * a
            sy = sy * (1 - a) + sh[1] * a
            rot = rot * (1 - a) + sh[2] * a

        act = self._anim
        if act is not None:
            if isinstance(act, dict):
                t = now - act["t0"]
                if t >= AN.act_seconds(act["kf"], act["ms"]):
                    self._anim = None      # 动作放完
                else:
                    a = AN.frame_at(act["kf"], t, act["ms"], act["loop"])
                    # pet_animate 元组语义：(sx, sy, rot, dx 水平, dy 垂直)
                    sx *= a[0]; sy *= a[1]; rot += a[2]; dx += a[3]; dy += a[4]
            else:  # 老生成器兜底
                try:
                    a = next(act)
                except StopIteration:
                    a = None
                    self._anim = None
                if a:
                    sx *= a[0]; sy *= a[1]; rot += a[2]; dx += a[3]; dy += a[4]
        self._apply(sx, sy, rot, dx, dy)
        # 定时补偿：本帧渲染花掉的时间从下一帧等待里扣掉，帧间隔才稳在 ANIM_MS
        spent = (time.perf_counter() - t_begin) * 1000.0
        self.root.after(max(1, int(ANIM_MS - spent)), self._anim_tick)

    # ------------------------------------------------------------ 事件
    def _on_press(self, e):
        self._press = (e.x_root, e.y_root, self.x, self.y)
        self._close_menu()

    def _on_drag(self, e):
        if not self._press:
            return
        x0, y0, wx0, wy0 = self._press
        self.x, self.y = wx0 + (e.x_root - x0), wy0 + (e.y_root - y0)
        # 拖动只搬窗口，不重合成画面（画面本来就没变）。
        # 高速拖动时鼠标事件能到 500~1000Hz，逐条合成会把主线程彻底压住 →
        # 事件越积越多，手感就是"拖不动 + 越拖越滞后"。这里合并成 ~120Hz 一次。
        self._queue_move()

    def _queue_move(self):
        if self._move_timer is not None:
            return
        # after_idle：事件队列一空就搬一次 → 延迟最低，又能在鼠标狂发事件时自动合并
        self._move_timer = self.root.after_idle(self._flush_move)

    def _flush_move(self):
        self._move_timer = None
        if self._canvas is None:
            return
        cw, ch = self._canvas_size
        padx, pady = self._canvas_pad
        geom = (cw, ch, int(self.x - padx), int(self.y - pady))
        if geom != self._win_geom:
            self._win_geom = geom
            try:
                self.win.geometry("%dx%d+%d+%d" % geom)
            except Exception:
                pass
        self._bubble_follow()

    def _on_release(self, e):
        if not self._press:
            return
        x0, y0, _, _ = self._press
        self._press = None
        self._flush_move()             # 把最后一次待搬运的位置落实，避免松手后差几个像素
        if math.hypot(e.x_root - x0, e.y_root - y0) <= DRAG_THRESHOLD:
            self._on_click(e)

    def _on_click(self, e=None):
        """戳一戳：与网页 pokeMascot 一致，按点击高度分头/肚/脚三档。"""
        # 双击回网页时（双击的第二下会再触发一次 release）不要顺带戳一戳，
        # 否则「回到网页」的回应会被 poke 台词顶掉
        if time.time() - getattr(self, "_last_double", 0.0) < 0.35:
            return
        part = "belly"
        if e is not None:
            ph = max(1, (self._pet_size[1] if self._pet_size else self.height))
            ry = (e.y_root - self.y) / ph
            part = "head" if ry < 0.42 else ("belly" if ry < 0.74 else "foot")
        act = {"head": "nuzzle", "belly": "jump", "foot": "shake"}[part]
        persona = self.shared.get("persona", "default")
        self.play_action(act, speak=False)
        self.say(poke_text(part, persona))
        self.burst("light")

    def _on_wheel(self, e):
        self.scale = min(2.5, max(0.4, self.scale * (1.1 if e.delta > 0 else 0.9)))
        self._render()
        self._bubble_follow()
        self._bubble_refresh_soon()   # 气泡字号/尺寸跟着缩放（防抖后重排）
        self._close_menu()

    def _on_double(self, e):
        self._last_double = time.time()
        self.open_site()

    def _on_right(self, e):
        self._show_menu(e.x_root, e.y_root)

    def _on_enter(self, e):
        self._shy_target = 1.0

    def _on_leave(self, e):
        self._shy_target = 0.0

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
            self.win.attributes("-topmost", bool(self._topmost))
            self.win.lift()
            self._bubble_raise()          # 主窗被 lift 后，气泡要重新顶到它上面
        else:
            self.win.withdraw()
            self._hide_bubble()
            self._close_menu()
        if bump:
            self.shared["rev"] = int(self.shared.get("rev", 0)) + 1
            self._save_state()

    # ------------------------------------------------------------ 桌面层级（置顶 / 只在桌面）
    def _apply_topmost(self, on, save=True):
        """置顶开关：开=永远浮在所有窗口之上（默认）；关=只待在桌面，会被别的窗口盖住。

        气泡是独立窗口，必须跟着一起切，否则主窗沉下去了、对话框还浮在最上面。
        """
        on = bool(on)
        self._topmost = on
        self.cfg["topmost"] = on
        try:
            self.win.attributes("-topmost", on)
        except Exception:
            pass
        if self.bubble is not None:
            self.bubble.set_topmost(on)
            if on and self.bubble.visible:
                self.bubble.raise_top()
        if save:
            save_json(CONFIG_PATH, self.cfg)
        return on

    def _toggle_topmost(self, quiet=False):
        on = self._apply_topmost(not self._topmost)
        if not quiet:
            persona = self.shared.get("persona", "default")
            if on:
                self.say(pl("layer.top_on", "好啦，我又顶到最前面了～", persona))
            else:
                self.say(pl("layer.top_off", "好，我就待在桌面上，会被别的窗口挡住～", persona))
        return on

    def apply_persona(self, pid, from_web=False, quiet=False):
        """切换性格：与网页 cfg.persona 同步；性格只改语气，不改任何判断。"""
        if pid not in PERSONA_IDS:
            return
        changed = self.shared.get("persona", "default") != pid
        self.shared["persona"] = pid
        if changed:
            self.shared["rev"] = int(self.shared.get("rev", 0)) + 1
        self._save_state()
        if not quiet and changed:
            meta = persona_meta(pid)
            self.play_action("nod", speak=False)
            self.say(meta.get("greet", ""))
        # 桌面右键切换时，把性格推给网页（网页以静默方式同步 UI）
        if changed and not from_web:
            self.bump_action("nod", from_web=True)
        # 菜单开着时原地重建，刷新性格勾选态
        if getattr(self, "_menu_visible", False):
            mx, my = getattr(self, "_menu_pos", (0, 0))
            self.root.after(0, lambda: (self._close_menu(), self._show_menu(mx, my)))

    def bump_action(self, name, from_web=False):
        self.shared["action"] = {"name": name, "seq": int(self.shared["action"].get("seq", 0)) + 1}
        self._save_state()
        if not from_web:
            self._cmd_q.put(("play", name))

    def open_site(self):
        """双击回到网页：网页还开着就把它拉到前台，没开才新开一个。"""
        site = (self.shared.get("siteUrl") or "").strip()
        if not site:
            site = (self.cfg.get("site_url") or "").strip()
        if not site:
            for f in os.listdir(BASE_DIR):
                if f.lower().endswith(".html") and "收藏夹" in f:
                    site = os.path.join(BASE_DIR, f).replace("\\", "/")
                    break
        if not site:
            self.say("右键「回到网页」先设置网址哦", tone="warn")
            return

        # 网页还开着吗？后台标签页的定时器会被浏览器节流（最长 1 分钟一次），
        # 所以窗口给 90 秒；页面真正关掉时会主动发 bye 心跳，能立刻判定。
        alive = (time.time() - self.page_seen) < 90.0
        if alive:
            # ① 网页上次在前台时记下的浏览器窗口 → 直接顶回前面（标签在后台也适用）
            if is_browser_hwnd(self.page_hwnd) and focus_hwnd(self.page_hwnd):
                self._ask_page_focus()
                self.say("我在网页那边等你呢～", duration=2000)
                return
            # ② 窗口句柄没了 → 按网页标题找（标题出现在标签栏时有效）
            hwnd = find_browser_by_title([self.page_title, "刘看山收藏夹", "刘看山"])
            if hwnd and focus_hwnd(hwnd):
                self.page_hwnd = hwnd
                self._ask_page_focus()
                self.say("我在网页那边等你呢～", duration=2000)
                return
        try:
            webbrowser.open(site)
            self.say("我去网页等你啦～")
        except Exception:
            self.say("没找到网页，右键可以设置网址", tone="warn")

    def _ask_page_focus(self):
        """请网页把自己切到前台标签（浏览器允许时生效，否则闪一下标签标题）。"""
        self.shared["focusSeq"] = int(self.shared.get("focusSeq", 0)) + 1
        self._save_state()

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
                raw = self.path
                path = raw.split("?")[0]
                qs = {}
                if "?" in raw:
                    try:
                        qs = urllib.parse.parse_qs(raw.split("?", 1)[1])
                    except Exception:
                        qs = {}
                if path == "/ping":
                    self._send({"ok": True, "app": "liukanshan-pet", "rev": pet.shared.get("rev", 0)})
                elif path == "/state":
                    # 网页每次轮询都带 b=1 心跳：记录标题/是否前台，双击时据此找窗口
                    if "b" in qs:
                        pet.page_seen = time.time()
                        t = (qs.get("t") or [""])[0].strip().lstrip("🔵").strip()
                        if t:
                            pet.page_title = t
                        pet.page_visible = (qs.get("v") or ["0"])[0] == "1"
                        if pet.page_visible and IS_WIN:
                            # 网页报「我在前台」时，记下当时的前台浏览器窗口
                            fg = ctypes.windll.user32.GetForegroundWindow()
                            if is_browser_hwnd(fg):
                                pet.page_hwnd = fg
                    self._send(pet.shared)
                else:
                    self._send({"error": "not found"}, 404)

            def do_POST(self):
                raw_path = self.path
                path = raw_path.split("?")[0]
                if "?bye" in raw_path:
                    # 网页关闭时 sendBeacon 通知：立刻判定「网页已关」，双击就新开
                    pet.page_seen = 0.0
                    pet.page_hwnd = 0
                    self._send({"ok": True})
                    return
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
                    if isinstance(data.get("persona"), str) and data["persona"]:
                        pet._cmd_q.put(("persona", data["persona"]))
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
        try:
            while True:
                kind, val = self._cmd_q.get_nowait()
                if kind == "wardrobe":
                    self.apply_wardrobe(val, bump=True)
                    self.say(pl("wd.set", "换好衣服啦～", self.shared.get("persona", "default")))
                elif kind == "visible":
                    self.set_visible(val, bump=True)
                elif kind == "persona":
                    # 性格由网页切换：网页已经播了 nod + greet，这里静默同步
                    self.apply_persona(val, from_web=True, quiet=True)
                elif kind == "action":
                    if val == "__site__":
                        self.open_site()
                    else:
                        self.bump_action(val, from_web=True)
                        self.play_action(val)
                elif kind == "play":
                    self.play_action(val)
                elif kind == "topmost":
                    self._toggle_topmost(quiet=True)
        except queue.Empty:
            pass
        self.root.after(120, self._drain_cmds)

    # ------------------------------------------------------------ 右键菜单（自绘，与网页风格一致）
    def _cjk_font(self, size, bold=False):
        """返回 tkinter Canvas 可用的字体元组（微软雅黑）。"""
        family = "Microsoft YaHei UI"
        if IS_WIN:
            return (family, size, "bold") if bold else (family, size)
        return (family, size)

    def _menu_emoji(self, glyph, size):
        return self._emoji("m" + glyph, glyph, size)

    def _layout_menu(self):
        """生成菜单项布局。返回 (items, w, h)。"""
        PAD = 10
        COL_W = 232          # 内容区宽度
        items = []
        y = PAD

        def row(glyph, label, cmd, h=32):
            nonlocal y
            items.append({"x0": PAD, "y0": y, "x1": PAD + COL_W, "y1": y + h,
                          "kind": "row", "glyph": glyph, "label": label, "cmd": cmd})
            y += h

        def group(title):
            nonlocal y
            items.append({"x0": PAD, "y0": y, "x1": PAD + COL_W, "y1": y + 24,
                          "kind": "group", "label": title})
            y += 24

        def sep():
            nonlocal y
            items.append({"x0": PAD, "y0": y, "x1": PAD + COL_W, "y1": y + 9, "kind": "sep"})
            y += 9

        def grid(entries, cols, cell_w, cell_h):
            nonlocal y
            rows = math.ceil(len(entries) / cols)
            for i, e in enumerate(entries):
                r, c = divmod(i, cols)
                x0 = PAD + c * cell_w
                yy0 = y + r * cell_h
                items.append({"x0": x0, "y0": yy0, "x1": x0 + cell_w - 2, "y1": yy0 + cell_h - 2,
                              "kind": "cell", "glyph": e["glyph"], "label": e["label"],
                              "on": e.get("on", False), "cmd": e["cmd"]})
            y += rows * cell_h

        # 顶部：回到网页
        row("🌐", "回到网页", self.open_site)
        sep()
        # 性格网格（3列 × 2行，与网页右键菜单同款，选中带勾）
        group("换个性格")
        cur_persona = self.shared.get("persona", "default")
        p_entries = []
        for p in PERSONAS:
            on = p["id"] == cur_persona
            short = PERSONA_SHORT.get(p["id"], p["label"][:2])
            p_entries.append({"glyph": p["icon"],
                              "label": ("✓" if on else "") + short,
                              "on": on,
                              "cmd": lambda pid=p["id"]: self._menu_persona(pid)})
        grid(p_entries, 3, 77, 42)
        sep()
        # 装扮网格（5列，点击即穿到对应槽位）
        group("换个装扮（点击即穿）")
        ward = self.shared["wardrobe"]
        entries = []
        for cid, (ico, name, slot) in CLOTHES.items():
            entries.append({"glyph": ico, "label": CLOTHES_SHORT.get(cid, name[:2]),
                            "on": ward.get(slot) == cid,
                            "cmd": lambda c=cid, s=slot: self._menu_wardrobe(s, c)})
        grid(entries, 5, 46, 48)
        row("🧹", "清空装扮", self._menu_clear, h=28)
        sep()
        # 动作网格（4列，点击不关菜单可连点）
        group("表情 / 动作")
        act_entries = []
        for a in ACTIONS:
            parts = ACT_LABEL[a].split(" ", 1)
            ico = parts[0]
            lb = parts[1] if len(parts) > 1 else a
            act_entries.append({"glyph": ico, "label": lb, "on": False,
                                "cmd": lambda n=a: self._menu_action(n)})
        grid(act_entries, 4, 57, 46)
        row("🎲", "随便来一个", self._menu_random, h=30)
        sep()
        # 桌面层级：置顶（默认，浮在所有窗口上）/ 只在桌面（会被别的窗口挡住）
        row("📌" if self._topmost else "🖥",
            "始终在最前 ✓" if self._topmost else "只留在桌面 ✓",
            self._menu_toggle_topmost, h=30)
        row("🙈" if self.visible else "👀", "隐藏到托盘" if self.visible else "显示刘看山",
            self._menu_toggle_visible, h=30)
        row("❌", "退出", self.quit, h=30)

        w = PAD * 2 + COL_W
        h = y + PAD
        return items, w, h

    def _make_menu_bg(self, w, h, radius=14):
        pad = 18
        img = Image.new("RGBA", (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
        # 阴影
        shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rounded_rectangle([pad, pad + 6, pad + w, pad + h + 6], radius=radius, fill=(0, 0, 0, 78))
        shadow = shadow.filter(ImageFilter.GaussianBlur(11))
        img = Image.alpha_composite(img, shadow)
        d = ImageDraw.Draw(img)
        # 白底卡片 + 浅蓝描边（网页 #fff / border #e6ecf5）
        d.rounded_rectangle([pad, pad, pad + w - 1, pad + h - 1], radius=radius,
                            fill=(255, 255, 255, 250), outline=(230, 236, 245, 255), width=1)
        return img, pad

    def _menu_place(self, win_w, win_h):
        """计算菜单位置：优先放在宠物左右两侧，避开宠物本体，并夹在屏幕内。
        返回 (x, y)。候选中选与宠物重叠最小、且不理想位移最小者。"""
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        # 用宠物实际矩形（self.x/self.y 是宠物基准左上角，_pet_size 是宠物尺寸），
        # 而非固定画布窗口矩形——否则菜单会离宠物很远或仍盖住宠物。
        px, py = self.x, self.y
        pw, ph = self._pet_size
        if pw <= 1: pw = 150
        if ph <= 1: ph = 210
        gap, margin = 10, 6
        pcx, pcy = px + pw // 2, py + ph // 2
        maxx, maxy = max(margin, sw - win_w - margin), max(margin, sh - win_h - margin)

        def clamp(v, hi): return max(margin, min(v, hi))
        def overlap(x, y):
            ix = max(0, min(x + win_w, px + pw) - max(x, px))
            iy = max(0, min(y + win_h, py + ph) - max(y, py))
            return ix * iy

        candidates = [
            (px + pw + gap, pcy - win_h // 2),   # 右
            (px - win_w - gap, pcy - win_h // 2), # 左
            (pcx - win_w // 2, py - win_h - gap), # 上
            (pcx - win_w // 2, py + ph + gap),    # 下
        ]
        best, best_score = None, None
        for cx, cy in candidates:
            x, y = clamp(cx, maxx), clamp(cy, maxy)
            score = (overlap(x, y), abs(x - cx) + abs(y - cy))  # 先不重叠，再少位移
            if best_score is None or score < best_score:
                best_score, best = score, (x, y)
        return best

    def _show_menu(self, x, y):
        self._close_menu()
        items, cw, ch = self._layout_menu()
        bg, pad = self._make_menu_bg(cw, ch)
        win_w, win_h = bg.size
        x, y = self._menu_place(win_w, win_h)
        self._menu_pos = (x, y)
        self._menu_visible = True

        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=CHROMA)
        self._make_transparent(win)
        win.geometry("%dx%d+%d+%d" % (win_w, win_h, x, y))

        canvas = tk.Canvas(win, width=win_w, height=win_h, bg=CHROMA,
                           highlightthickness=0, bd=0)
        canvas.pack()
        # bg 是带透明圆角+阴影的 RGBA。convert("RGB") 会把透明区变成黑色，
        # 而窗口只抠洋红(CHROMA)，于是留下黑背板。做法：先合成到白底（阴影渐变浅灰），
        # 再把原透明区(alpha 极小)填成洋红，让 -transparentcolor 干净抠掉 → 圆角外全透明。
        white = Image.new("RGBA", bg.size, (255, 255, 255, 255))
        card = Image.alpha_composite(white, bg)
        transparent = bg.getchannel("A").point(lambda v: 255 if v < 8 else 0)
        card.paste((255, 0, 255, 255), (0, 0), transparent)
        tkimg = ImageTk.PhotoImage(card.convert("RGB"))
        canvas.create_image(0, 0, image=tkimg, anchor="nw")
        self._menu_imgs = [tkimg]

        font_txt = self._cjk_font(12)
        font_grp = self._cjk_font(10, bold=True)
        font_cell = self._cjk_font(9)

        # 第一遍：所有选中态背景（画在最底，避免盖住文字）
        for it in items:
            if it["kind"] == "cell" and it.get("on"):
                bx0, by0 = it["x0"] + pad, it["y0"] + pad
                bx1, by1 = it["x1"] + pad, it["y1"] + pad
                canvas.create_rectangle(bx0, by0, bx1, by1, fill="#e7f0ff",
                                        outline="#9dc2ff", width=1)
        # 悬停高亮矩形（选中框之上、文字之下）
        self._menu_hl = canvas.create_rectangle(0, 0, 0, 0, fill="#eef4ff", outline="", state="hidden")

        # 第二遍：分隔线 / 分组标题 / 图标 / 文字
        for it in items:
            bx0, by0, bx1, by1 = it["x0"] + pad, it["y0"] + pad, it["x1"] + pad, it["y1"] + pad
            if it["kind"] == "sep":
                canvas.create_line(bx0, (by0 + by1) // 2, bx1, (by0 + by1) // 2, fill="#eef0f4")
            elif it["kind"] == "group":
                canvas.create_text(bx0 + 2, by0 + 11, text=it["label"], anchor="w",
                                   font=font_grp, fill="#8a97a8")
            elif it["kind"] == "row":
                eimg = self._menu_emoji(it["glyph"], 17)
                tkim = ImageTk.PhotoImage(eimg)
                self._menu_imgs.append(tkim)
                canvas.create_image(bx0 + 12, (by0 + by1) // 2, image=tkim, anchor="center")
                canvas.create_text(bx0 + 30, (by0 + by1) // 2, text=it["label"], anchor="w",
                                   font=font_txt, fill="#243b53")
            elif it["kind"] == "cell":
                cx = (bx0 + bx1) // 2
                eimg = self._menu_emoji(it["glyph"], 17)
                tkim = ImageTk.PhotoImage(eimg)
                self._menu_imgs.append(tkim)
                canvas.create_image(cx, by0 + 16, image=tkim, anchor="center")
                canvas.create_text(cx, by1 - 8, text=it["label"], anchor="center",
                                   font=font_cell, fill="#6b7a8d")

        self._menu_win = win
        self._menu_canvas = canvas
        self._menu_items = items
        self._menu_pad = pad
        canvas.bind("<Motion>", self._menu_motion)
        canvas.bind("<Button-1>", self._menu_click)
        self.root.bind_all("<Button-1>", self._menu_global_click, add="+")
        self.root.bind_all("<Button-3>", self._menu_global_click, add="+")
        # Tk 的 bind_all 只收得到本程序的点击；点桌面其它程序用全局鼠标钩子捕获
        self._install_mouse_hook()

    # ---- 全局鼠标钩子：捕获"点击桌面别处"关闭菜单（事件驱动，不受焦点影响）
    def _install_mouse_hook(self):
        if not IS_WIN or getattr(self, "_mouse_hook", None):
            return
        try:
            u = ctypes.windll.user32
            u.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                         ctypes.c_void_p, ctypes.c_void_p]
            u.CallNextHookEx.restype = ctypes.c_ssize_t
            HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_int,
                                          ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM)

            class MSLL(ctypes.Structure):
                _fields_ = [("pt", ctypes.wintypes.POINT),
                            ("mouseData", ctypes.wintypes.DWORD),
                            ("flags", ctypes.wintypes.DWORD),
                            ("time", ctypes.wintypes.DWORD),
                            ("dwExtraInfo", ctypes.c_size_t)]

            def on_mouse(nCode, wParam, lParam):
                if nCode >= 0 and wParam == 0x0201:  # WM_LBUTTONDOWN
                    try:
                        info = ctypes.cast(lParam, ctypes.POINTER(MSLL)).contents
                        self._outside_clicks.put((info.pt.x, info.pt.y))
                    except Exception:
                        pass
                try:
                    return u.CallNextHookEx(None, nCode, wParam, lParam) or 0
                except Exception:
                    return 0

            proc = HOOKPROC(on_mouse)  # 必须持有引用，否则会被 GC 回收导致崩溃
            u.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p,
                                            ctypes.c_void_p, ctypes.c_uint]
            u.SetWindowsHookExW.restype = ctypes.c_void_p
            handle = u.SetWindowsHookExW(14, proc, None, 0)  # WH_MOUSE_LL = 14
            if handle:
                self._mouse_hook = (handle, proc)
                self.root.after(40, self._drain_outside_clicks)
        except Exception:
            pass

    def _uninstall_mouse_hook(self):
        """摘掉全局鼠标钩子（菜单关闭后立刻调用，别让它一直挂在输入链上）。"""
        hk = getattr(self, "_mouse_hook", None)
        if not hk:
            return
        self._mouse_hook = None
        try:
            ctypes.windll.user32.UnhookWindowsHookEx(hk[0])
        except Exception:
            pass
        try:
            while True:
                self._outside_clicks.get_nowait()
        except queue.Empty:
            pass

    def _drain_outside_clicks(self):
        running = getattr(self, "_mouse_hook", None) is not None
        try:
            while True:
                cx, cy = self._outside_clicks.get_nowait()
                if not self._menu_win:
                    continue
                mx, my = self._menu_win.winfo_rootx(), self._menu_win.winfo_rooty()
                mw, mh = self._menu_win.winfo_width(), self._menu_win.winfo_height()
                # 点在菜单矩形外（含桌面空白处）→ 关菜单；菜单内交给 canvas 自己处理
                if not (mx <= cx <= mx + mw and my <= cy <= my + mh):
                    self._close_menu()
        except queue.Empty:
            pass
        # 只要钩子还在就一直消费（菜单关闭后重开仍要生效）
        if running:
            self.root.after(40, self._drain_outside_clicks)

    def _menu_hit(self, mx, my):
        pad = self._menu_pad
        for it in self._menu_items:
            if it["kind"] == "sep":
                continue
            if it["x0"] + pad <= mx <= it["x1"] + pad and it["y0"] + pad <= my <= it["y1"] + pad:
                return it
        return None

    def _menu_motion(self, e):
        it = self._menu_hit(e.x, e.y)
        if it and it["kind"] in ("row", "cell") and self._menu_hl:
            pad = self._menu_pad
            self._menu_canvas.coords(self._menu_hl, it["x0"] + pad, it["y0"] + pad,
                                     it["x1"] + pad, it["y1"] + pad)
            self._menu_canvas.itemconfigure(self._menu_hl, state="normal")
        elif self._menu_hl:
            self._menu_canvas.itemconfigure(self._menu_hl, state="hidden")

    def _menu_click(self, e):
        it = self._menu_hit(e.x, e.y)
        if not it or it["kind"] not in ("row", "cell"):
            return
        # 动作 / 装扮：点了不关菜单，可连点（与网页一致）
        if it["kind"] == "cell":
            it["cmd"]()
            return
        # 行项目：执行后关闭
        cmd = it["cmd"]
        self._close_menu()
        cmd()

    def _menu_global_click(self, e):
        if not self._menu_win:
            return
        if e.widget == self._menu_canvas:
            return
        self._close_menu()

    def _close_menu(self):
        if self._menu_win:
            try:
                self.root.unbind_all("<Button-1>")
                self.root.unbind_all("<Button-3>")
            except Exception:
                pass
            try:
                self._menu_win.destroy()
            except Exception:
                pass
        self._menu_win = None
        self._menu_canvas = None
        self._menu_items = []
        self._menu_imgs = []
        self._menu_hl = None
        self._menu_visible = False
        # 菜单关掉就立刻摘掉全局鼠标钩子：WH_MOUSE_LL 是串在系统输入链上的，
        # 留着它会拖慢每一次鼠标移动（拖动时尤其明显），只有菜单开着才需要它
        self._uninstall_mouse_hook()

    def _menu_wardrobe(self, slot, cid):
        w = dict(self.shared["wardrobe"])
        # 再点一次已穿的衣服 = 脱下该槽位（无需单独的"摘下"格子）
        w[slot] = "none" if w.get(slot) == cid else cid
        self.apply_wardrobe(w, bump=True)
        self.play_action("cheer", speak=False)
        self.say(pl("wd.set", "换好啦，好看吗～", self.shared.get("persona", "default")))
        # 原地重建菜单，刷新选中态（延迟到事件处理完成后，避免销毁正在处理的 canvas）
        if getattr(self, "_menu_visible", False):
            mx, my = self._menu_pos
            def rebuild():
                self._close_menu()
                self._show_menu(mx, my)
            self.root.after(0, rebuild)

    def _menu_clear(self):
        self.apply_wardrobe(dict(DEFAULT_SHARED["wardrobe"]), bump=True)
        self.play_action("cheer", speak=False)
        self.say(pl("wd.clear", "回到最初的样子，也很好～", self.shared.get("persona", "default")))
        self._close_menu()

    def _menu_action(self, name):
        self.bump_action(name, from_web=True)
        self.play_action(name)

    def _menu_persona(self, pid):
        self.apply_persona(pid, from_web=False)

    def _menu_random(self):
        name = random.choice(ACTIONS)
        self.bump_action(name, from_web=True)
        self.play_action(name)

    def _menu_toggle_visible(self):
        self.set_visible(not self.visible, bump=True)

    def _menu_toggle_topmost(self):
        self._toggle_topmost()
        # 同 _menu_wardrobe：延迟一帧重建菜单，刷新 ✓ 与图标
        if getattr(self, "_menu_visible", False):
            mx, my = self._menu_pos
            def rebuild():
                self._close_menu()
                self._show_menu(mx, my)
            self.root.after(0, rebuild)

    # ------------------------------------------------------------ 气泡 / 待机
    def _bubble_ensure(self):
        if self.bubble is None:
            self.bubble = BB.BubbleWindow(self.root, tk)
            if not self._topmost:
                self.bubble.set_topmost(False)
        return self.bubble

    def _bubble_raise(self):
        """把气泡重新顶到宠物窗口之上（主窗 lift / 重设置顶之后必须做）。"""
        b = self.bubble
        if b is None or not getattr(b, "visible", False):
            return
        try:
            b.raise_top()
        except Exception:
            pass

    def say(self, text, duration=2800, tone="normal"):
        """说话：网页同款白底圆角气泡（PIL 抗锯齿 + 逐像素透明），会跟着宠物一起动。"""
        if not text:
            return
        self._bubble_text = (str(text), tone)
        self._bubble_place()
        self._bubble_hide_at = time.time() + duration / 1000.0
        if self._bubble_timer:
            try:
                self.root.after_cancel(self._bubble_timer)
            except Exception:
                pass
        self._bubble_timer = self.root.after(duration, self._hide_bubble)

    def _bubble_place(self):
        """按宠物当前位置摆放气泡：优先头顶，上方放不下就翻到脚下。"""
        if not self._bubble_text:
            return
        text, tone = self._bubble_text
        b = self._bubble_ensure()
        k = self._bubble_scale()
        pw, ph = self._pet_size
        cx = int(self.x + pw / 2)
        # 用「看得见的头顶/脚底」，不是图片外框：
        # 服装（帽子、恐龙头套）会顶到立绘可见区上沿，按外框摆的话气泡尾巴会插进帽子
        head_y = int(self.y + getattr(self, "_vis_top", 0))
        foot_y = int(self.y + getattr(self, "_vis_bottom", ph))
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        # 放大后气泡会很宽：给它一个不超过屏宽 62% 的上限（按缩放反算回"逻辑宽度"）
        cap = min(880.0, sw * 0.62)
        max_tw = min(BB.MAX_W * k, cap) / k

        img, meta = BB.render(text, tone=tone, scale=k, max_text_w=max_tw)
        bx = int(round(cx - meta["tail"][0]))
        by = int(round(head_y - meta["tail"][1] - BUBBLE_GAP * k))
        side = "bottom"
        if by < 4:                                   # 头顶没空间 → 尾巴朝上放在脚下
            side = "top"
            img, meta = BB.render(text, tone=tone, tail_side="top", scale=k, max_text_w=max_tw)
            by = max(4, int(round(foot_y + BUBBLE_GAP * k - meta["tail"][1])))
        bx = max(4, min(bx, sw - img.width - 4))
        by = max(4, min(by, sh - img.height - 4))
        # 被屏幕边缘挤偏 → 重画一次，让尾巴仍然指着宠物
        want = cx - bx
        if abs(want - meta["tail"][0]) > 3:
            img, meta = BB.render(text, tone=tone, tail_x=int(want), tail_side=side,
                                  scale=k, max_text_w=max_tw)
            bx = max(4, min(cx - int(meta["tail"][0]), sw - img.width - 4))
        b.show(img, bx, by)
        b.raise_top()                # 对话框永远压在服装之上
        self._bubble_offset = (bx - int(self.x), by - int(self.y))

    def _bubble_scale(self):
        """气泡尺寸系数：随桌宠缩放，但比线性略缓（小体型字不会小到看不清，大体型不过分夸张）。"""
        return max(0.72, min(2.2, float(self.scale) ** 0.85))

    def _bubble_refresh_soon(self):
        """缩放后气泡要跟着改字号/尺寸；滚轮连发，防抖到停下来再重绘（重绘较重）。"""
        if self.bubble is None or not self.bubble.visible or not self._bubble_text:
            return
        if self._bubble_rtimer:
            try:
                self.root.after_cancel(self._bubble_rtimer)
            except Exception:
                pass
        self._bubble_rtimer = self.root.after(70, self._bubble_refresh)

    def _bubble_refresh(self):
        self._bubble_rtimer = None
        if self.bubble is not None and self.bubble.visible and self._bubble_text:
            self._bubble_place()

    def _bubble_follow(self):
        """拖动/缩放时气泡跟着走（只搬位置，不重传像素）。"""
        if self.bubble is not None and self.bubble.visible:
            ox, oy = self._bubble_offset
            self.bubble.move_fast(int(self.x) + ox, int(self.y) + oy)

    def _hide_bubble(self):
        self._bubble_timer = None
        if self._bubble_rtimer:
            try:
                self.root.after_cancel(self._bubble_rtimer)
            except Exception:
                pass
            self._bubble_rtimer = None
        if self.bubble is not None:
            self.bubble.hide()
        self._bubble_text = None

    def _idle_action(self):
        if self.visible:
            self.play_action(random.choice(["wave", "think", "stretch", "cute", "nod", "spin"]), speak=False)
        self.root.after(random.randint(35, 60) * 1000, self._idle_action)

    # ------------------------------------------------------------ 托盘
    def _start_tray(self):
        try:
            import pystray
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

            def toggle_top(icon, item):
                self._cmd_q.put(("topmost", not self._topmost))

            menu = pystray.Menu(
                pystray.MenuItem("显示刘看山", show),
                pystray.MenuItem("隐藏刘看山", hide),
                pystray.MenuItem("回到网页", site),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("始终在最前（取消则只留在桌面）", toggle_top,
                                 checked=lambda i: self._topmost),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", exit_app),
            )
            self._tray = pystray.Icon("liukanshan", img, "刘看山桌宠", menu)
            threading.Thread(target=self._tray.run, daemon=True).start()
        except Exception as e:
            print("托盘不可用:", e)

    # ------------------------------------------------------------ 自测 / 退出
    def _selftest(self):
        self.apply_wardrobe({"head": "tophat", "neck": "scarf", "body": "vest", "hand": "book"})
        self.play_action("jump")
        self.root.after(600, lambda: self.play_action("spin"))
        self.root.after(1200, lambda: self.play_action("love"))
        self.root.after(1600, self._show_menu_test)
        self.root.after(2000, lambda: self.apply_wardrobe({"head": "none", "neck": "none", "body": "none", "hand": "none"}))
        self.root.after(2600, lambda: self.set_visible(True))
        self.root.after(3200, self.quit)
        print("SELFTEST PASS: 换装/动作/贴饰/粒子/腮红/菜单/显隐 均正常")

    def _show_menu_test(self):
        try:
            items, w, h = self._layout_menu()
            self._show_menu(400, 200)
            self.root.after(400, self._close_menu)
        except Exception as e:
            import traceback
            print("MENU TEST FAIL:", e)
            traceback.print_exc()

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
        self._close_menu()
        for t in ("_canvas_timer", "_bubble_rtimer", "_bubble_timer"):
            h = getattr(self, t, None)
            if h:
                try:
                    self.root.after_cancel(h)
                except Exception:
                    pass
                setattr(self, t, None)
        try:  # 卸载全局鼠标钩子
            if getattr(self, "_mouse_hook", None):
                ctypes.windll.user32.UnhookWindowsHookEx(self._mouse_hook[0])
                self._mouse_hook = None
        except Exception:
            pass
        try:
            if self.bubble is not None:
                self.bubble.destroy()
                self.bubble = None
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
