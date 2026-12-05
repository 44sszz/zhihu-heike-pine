# -*- coding: utf-8 -*-
"""桌宠聊天气泡 pet_bubble.py

网页 `#speech-bubble` 的桌面复刻 + 美化：
  · 白底、大圆角（曲线）、柔和投影、下缘圆润小尾巴（自动指向宠物）
  · 3 倍超采样绘制后 LANCZOS 缩小 → 边缘真正抗锯齿（不是色键硬边）
  · Windows 分层窗口 UpdateLayeredWindow 逐像素 alpha → 投影半透明自然过渡
  · 字号/行距/最大宽度按网页 14px / line-height 1.5 的比例缩放
  · 中文自动换行（避头标点不出现在行首）+ 彩色 emoji 混排

对外接口：
    img, meta = render(text, ...)      # 纯绘制，返回 RGBA 图与尾巴坐标
    b = BubbleWindow(root)             # 分层窗口（自动兜底为色键窗口）
    b.show(img, x, y) / b.move(x, y) / b.hide()
"""
import os
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

IS_WIN = sys.platform.startswith("win")

SS = 3                      # 超采样倍数
RADIUS = 17                 # 圆角半径（逻辑像素）
PAD_X, PAD_Y = 15, 11       # 内边距（对齐网页 11px 15px）
TAIL_W, TAIL_H = 17, 9      # 尾巴宽/高
BLUR, SHADOW_DY = 11, 5     # 投影模糊半径 / 下移量
MIN_W = 116                 # 气泡最小宽度
MAX_W = 286                 # 文字最大宽度
FONT_PX = 14                # 与网页 #speech-bubble 的 14px 对齐

TONES = {
    "normal": {"bg": (255, 255, 255), "bg2": (246, 250, 255),
               "border": (223, 234, 250), "text": (27, 36, 48)},
    "warn": {"bg": (255, 247, 248), "bg2": (255, 238, 241),
             "border": (255, 210, 217), "text": (188, 32, 48)},
}

_FONT_CANDIDATES = [
    "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf", "/System/Library/Fonts/PingFang.ttc",
]
_EMOJI_CANDIDATES = [
    "C:/Windows/Fonts/seguiemj.ttf", "/System/Library/Fonts/Apple Color Emoji.ttc",
]


def _pick(paths):
    for p in paths:
        if os.path.exists(p):
            return p
    return None


FONT_MAIN = _pick(_FONT_CANDIDATES)
FONT_EMOJI = _pick(_EMOJI_CANDIDATES)

# 行首禁则：这些字符不能出现在行首（遇到就并入上一行）
_NO_LINE_START = "，。、！？；：）】》」』”’,.!?;:)]}%…·～"
_EMOJI_EXTRA = set("★☆♥♡❤✨☀☁☂☃⚡❄✋✌")


def _font(path, size):
    try:
        return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)
    except Exception:
        try:
            return ImageFont.load_default(size)
        except Exception:
            return ImageFont.load_default()


def _is_emoji(ch):
    o = ord(ch)
    if ch in _EMOJI_EXTRA:
        return True
    return (0x1F000 <= o <= 0x1FAFF) or (0x2600 <= o <= 0x27BF) or (0x2B00 <= o <= 0x2BFF)


# --------------------------------------------------------------- 排版
def _tokens(text, font, efont, scale):
    """把文本拆成 (字符, 是否emoji, 宽度) 序列。"""
    out = []
    for ch in text:
        if ch == "\r":
            continue
        if ch == "\n":
            out.append(("\n", False, 0.0))
            continue
        if _is_emoji(ch):
            out.append((ch, True, font.size * 1.06))
        else:
            try:
                w = font.getlength(ch)
            except Exception:
                w = font.size * 0.6
            out.append((ch, False, w))
    return out


def _wrap(tokens, max_w):
    lines, cur, cur_w = [], [], 0.0
    for ch, em, w in tokens:
        if ch == "\n":
            lines.append(cur)
            cur, cur_w = [], 0.0
            continue
        if cur and cur_w + w > max_w:
            if ch in _NO_LINE_START:          # 避头标点：贴着上一行走
                cur.append((ch, em, w))
                lines.append(cur)
                cur, cur_w = [], 0.0
                continue
            lines.append(cur)
            cur, cur_w = [(ch, em, w)], w
        else:
            cur.append((ch, em, w))
            cur_w += w
    lines.append(cur)
    return lines


def render(text, max_text_w=MAX_W, font_size=FONT_PX, tone="normal",
           tail_x=None, tail_side="bottom", scale=1.0):
    """绘制气泡。返回 (RGBA 图, meta)；meta['tail'] 是尾巴尖在图中坐标（逻辑像素）。

    tail_x 也是逻辑像素（相对气泡左边缘），用于气泡被屏幕边缘挤偏时仍指向宠物。
    scale：整体缩放（桌宠放大时气泡跟着放大）。字号、内边距、圆角、尾巴、投影、
           最小/最大宽度都按同一比例走，所以放大后仍然"比例正确"，不是小气泡配大字。
    """
    T = TONES.get(tone, TONES["normal"])
    S = SS
    k = max(0.55, min(2.6, float(scale or 1.0)))
    f_px = max(9.0, font_size * k)
    radius = RADIUS * k
    pad_x = PAD_X * k
    pad_y = PAD_Y * k
    tail_w = TAIL_W * k
    tail_h = TAIL_H * k
    blur = BLUR * k
    shadow_dy = SHADOW_DY * k
    min_w = MIN_W * k
    max_w = max_text_w * k

    text = str(text or "").strip()
    fs = int(round(f_px * S))
    font = _font(FONT_MAIN, fs)
    efont = _font(FONT_EMOJI, int(round(fs * 1.02)))
    asc, desc = font.getmetrics()
    line_h = max(int(round(f_px * 1.55 * S)), asc + desc)

    lines = _wrap(_tokens(text, font, efont, S), max_w * S)
    text_w = max([sum(t[2] for t in ln) for ln in lines] or [0])
    body_w = max(int(min_w * S), int(text_w + pad_x * 2 * S))
    body_h = int(round(len(lines) * line_h + pad_y * 2 * S))

    tail_zone = int(round(tail_h * S))
    body_top = tail_zone if tail_side == "top" else 0
    W = body_w
    H = body_h + tail_zone

    # ---- 形状蒙版（圆角矩形 + 曲线尾巴）
    mask = Image.new("L", (W, H), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, body_top, W - 1, body_top + body_h - 1],
                         radius=radius * S, fill=255)
    if tail_x is None:
        tail_x = W // 2
    else:
        tail_x = int(tail_x * S)          # 逻辑像素 → 超采样坐标
    tip_x = int(max(radius * S + tail_w * S, min(tail_x, W - radius * S - tail_w * S)))
    if tail_side == "bottom":
        y0 = body_top + body_h - 1
        tip = (tip_x, y0 + tail_zone - 1)
    else:
        y0 = body_top + 1
        tip = (tip_x, y0 - tail_zone + 1)
    md.polygon([(tip_x - tail_w * S // 2, y0), (tip_x + tail_w * S // 2, y0), tip], fill=255)
    # 尾巴尖做成圆头（曲线而非尖角）
    r = max(2, int(2.2 * S * min(1.0, k)))
    md.ellipse([tip[0] - r, tip[1] - r, tip[0] + r, tip[1] + r], fill=255)

    # ---- 外框：整图留出投影空间
    mx = int(blur * S * 1.6) + 4
    my = mx
    IW, IH = W + mx * 2, H + my * 2

    # 投影
    shadow = Image.new("L", (IW, IH), 0)
    shadow.paste(mask, (mx, my + int(shadow_dy * S)))
    shadow = shadow.filter(ImageFilter.GaussianBlur(blur * S * 0.55))
    shadow = shadow.point(lambda v: int(v * 0.46))
    out = Image.new("RGBA", (IW, IH), (0, 0, 0, 0))
    out.paste(Image.new("RGBA", (IW, IH), (13, 32, 64, 255)), (0, 0), shadow)

    # 主体：极轻的竖向渐变（白 → 极浅蓝白），比纯白更有体积感
    grad = Image.new("RGB", (IW, IH))
    gd = ImageDraw.Draw(grad)
    for y in range(IH):
        t = min(1.0, max(0.0, (y - my) / max(1, H)))
        gd.line([(0, y), (IW, y)], fill=tuple(
            int(T["bg"][i] + (T["bg2"][i] - T["bg"][i]) * t) for i in range(3)))
    body_rgba = grad.convert("RGBA")
    body_alpha = Image.new("L", (IW, IH), 0)
    body_alpha.paste(mask, (mx, my))
    body_rgba.putalpha(body_alpha)
    out = Image.alpha_composite(out, body_rgba)

    # 描边：蒙版膨胀 1px 减去自身 → 跟随轮廓（含尾巴）的柔和细线
    dil = mask.filter(ImageFilter.MaxFilter(3))
    ring = ImageChops.subtract(dil, mask)
    ra = Image.new("L", (IW, IH), 0)
    ra.paste(ring, (mx, my))
    ring_img = Image.new("RGBA", (IW, IH), T["border"] + (0,))
    ring_img.putalpha(ra.point(lambda v: int(v * 0.85)))
    out = Image.alpha_composite(out, ring_img)

    # ---- 文字
    d = ImageDraw.Draw(out)
    base_y = my + body_top + int(pad_y * S) + (line_h - (asc + desc)) // 2 + asc
    for i, ln in enumerate(lines):
        x = mx + int(pad_x * S)
        y = base_y + i * line_h
        for ch, em, w in ln:
            try:
                if em:
                    d.text((x, y), ch, font=efont, fill=T["text"], anchor="ls",
                           embedded_color=True)
                else:
                    d.text((x, y), ch, font=font, fill=T["text"], anchor="ls")
            except Exception:
                pass
            x += w

    img = out.resize((max(1, IW // S), max(1, IH // S)), Image.LANCZOS)
    meta = {"tail": ((mx + tip[0]) / S, (my + tip[1]) / S),
            "body": (mx / S, (my + body_top) / S, body_w / S, body_h / S),
            "size": img.size}
    return img, meta


# --------------------------------------------------------------- 分层窗口
if IS_WIN:
    import ctypes
    from ctypes import wintypes

    class _BMIH(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
                    ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                    ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                    ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                    ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
                    ("biClrImportant", ctypes.c_uint32)]

    class _BMI(ctypes.Structure):
        _fields_ = [("bmiHeader", _BMIH), ("bmiColors", ctypes.c_uint32 * 3)]

    class _BLENDFUNC(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                    ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

    _u32 = ctypes.windll.user32
    _g32 = ctypes.windll.gdi32
    _u32.GetDC.restype = ctypes.c_void_p
    _u32.GetDC.argtypes = [ctypes.c_void_p]
    _u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _u32.GetAncestor.restype = ctypes.c_void_p
    _u32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    _g32.CreateCompatibleDC.restype = ctypes.c_void_p
    _g32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    _g32.CreateDIBSection.restype = ctypes.c_void_p
    _g32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.POINTER(_BMI), ctypes.c_uint32,
                                      ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                      ctypes.c_uint32]
    _g32.SelectObject.restype = ctypes.c_void_p
    _g32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _g32.DeleteObject.argtypes = [ctypes.c_void_p]
    _g32.DeleteDC.argtypes = [ctypes.c_void_p]
    _u32.UpdateLayeredWindow.restype = wintypes.BOOL
    _u32.UpdateLayeredWindow.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(wintypes.POINT),
        ctypes.POINTER(wintypes.SIZE), ctypes.c_void_p, ctypes.POINTER(wintypes.POINT),
        ctypes.c_uint32, ctypes.POINTER(_BLENDFUNC), ctypes.c_uint32]

    _ULW_ALPHA = 0x02
    _AC_SRC_ALPHA = 0x01
    _GWL_EXSTYLE = -20
    _WS_EX_LAYERED = 0x00080000
    _WS_EX_TRANSPARENT = 0x00000020
    _WS_EX_TOOLWINDOW = 0x00000080
    _WS_EX_NOACTIVATE = 0x08000000

    _HWND_TOPMOST = ctypes.c_void_p(-1)
    _HWND_NOTOPMOST = ctypes.c_void_p(-2)
    _SWP_NOSIZE = 0x0001
    _SWP_NOMOVE = 0x0002
    _SWP_NOZORDER = 0x0004
    _SWP_NOACTIVATE = 0x0010
    _u32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_uint]
    _u32.SetWindowPos.restype = wintypes.BOOL


def _premultiplied_bgra(img):
    """PIL RGBA → UpdateLayeredWindow 需要的预乘 BGRA 字节。"""
    r, g, b, a = img.split()
    r = ImageChops.multiply(r, a)
    g = ImageChops.multiply(g, a)
    b = ImageChops.multiply(b, a)
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


class BubbleWindow:
    """无边框、置顶、逐像素透明的气泡窗口；点击穿透（不抢焦点、不挡操作）。"""

    def __init__(self, root, tk):
        self.tk = tk
        self.root = root
        self.visible = False
        self.size = (0, 0)
        self.pos = (-4000, -4000)
        self._hwnd = None
        self._dc = None
        self._bmp = None
        self._ok = False
        self.top = tk.Toplevel(root)
        self.top.withdraw()                 # 先藏起来，配好分层样式再显示，避免闪一下
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        try:
            self.top.attributes("-alpha", 1.0)
        except Exception:
            pass
        self.top.configure(bg="#000000")
        self.top.geometry("1x1+-4000+-4000")
        if IS_WIN:
            try:
                self._init_layered()
            except Exception as e:
                print("分层窗口不可用，退回色键模式:", e)
                self._ok = False
        self.top.deiconify()
        self.top.update_idletasks()
        if not self._ok:
            self.top.attributes("-transparentcolor", "#010203")
            self.top.configure(bg="#010203")
            self._lbl = tk.Label(self.top, bd=0, bg="#010203")
            self._lbl.pack()

    # ---------------------------------------------------------- 初始化
    def _init_layered(self):
        self._screen_dc = ctypes.c_void_p(_u32.GetDC(None))
        get_l = _u32.GetWindowLongPtrW if hasattr(_u32, "GetWindowLongPtrW") else _u32.GetWindowLongW
        set_l = _u32.SetWindowLongPtrW if hasattr(_u32, "SetWindowLongPtrW") else _u32.SetWindowLongW
        get_l.restype = ctypes.c_void_p
        get_l.argtypes = [ctypes.c_void_p, ctypes.c_int]
        set_l.restype = ctypes.c_void_p
        set_l.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        self._get_l, self._set_l = get_l, set_l
        self._ok = True
        self._resolve_hwnd()

    def _resolve_hwnd(self):
        """取真正的顶层句柄并挂上分层样式。

        Tk 在 withdraw/deiconify 或 overrideredirect 变化时会重建窗口，
        句柄会变，所以每次绘制前都核对一次（旧的句柄画上去是看不见的）。
        """
        wid = self.top.winfo_id()
        hwnd = _u32.GetAncestor(ctypes.c_void_p(wid), 2) or wid
        if self._hwnd is not None and self._hwnd.value == hwnd:
            return
        self._hwnd = ctypes.c_void_p(hwnd)
        ex = self._get_l(self._hwnd, _GWL_EXSTYLE) or 0
        self._set_l(self._hwnd, _GWL_EXSTYLE,
                    ctypes.c_void_p(ex | _WS_EX_LAYERED | _WS_EX_TRANSPARENT
                                    | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE))

    # ---------------------------------------------------------- 层级
    def raise_top(self):
        """把气泡顶到最前（在宠物窗口之上）。

        气泡和桌宠是两个独立的置顶窗口，谁在上面取决于最后一次 raise：
        桌宠只要被 lift / 重设 topmost，就会盖住气泡，表现为「帽子压住对话框」。
        所以每次摆放气泡后都把它重新插到最前，保证对话框永远在服装之上。
        """
        if self._ok:
            self._resolve_hwnd()
            try:
                _u32.SetWindowPos(self._hwnd, _HWND_TOPMOST, 0, 0, 0, 0,
                                  _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)
                return
            except Exception:
                pass
        try:
            self.top.lift()
        except Exception:
            pass

    def set_topmost(self, on):
        """跟随主窗口的「置顶 / 只在桌面」设置；否则主窗口沉下去、气泡还浮在最上面。"""
        try:
            self.top.attributes("-topmost", bool(on))
        except Exception:
            pass

    # ---------------------------------------------------------- 绘制
    def _upload(self, img, x, y):
        if self._ok:
            self._resolve_hwnd()
        w, h = img.size
        bmi = _BMI()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BMIH)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h          # 负值：自上而下
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        hbmp = _g32.CreateDIBSection(self._screen_dc, ctypes.byref(bmi), 0,
                                     ctypes.byref(bits), None, 0)
        data = _premultiplied_bgra(img)
        ctypes.memmove(bits, data, len(data))
        hdc_mem = _g32.CreateCompatibleDC(self._screen_dc)
        old = _g32.SelectObject(hdc_mem, hbmp)

        pt_dst = wintypes.POINT(int(x), int(y))
        sz = wintypes.SIZE(w, h)
        pt_src = wintypes.POINT(0, 0)
        bf = _BLENDFUNC(0, 0, 255, _AC_SRC_ALPHA)
        _u32.UpdateLayeredWindow(self._hwnd, self._screen_dc, ctypes.byref(pt_dst),
                                 ctypes.byref(sz), hdc_mem, ctypes.byref(pt_src), 0,
                                 ctypes.byref(bf), _ULW_ALPHA)
        if self._dc:
            try:
                _g32.SelectObject(self._dc, self._old)
                _g32.DeleteDC(self._dc)
                _g32.DeleteObject(self._bmp)
            except Exception:
                pass
        self._dc, self._bmp, self._old = hdc_mem, hbmp, old
        self.size = (w, h)
        self.pos = (int(x), int(y))

    def show(self, img, x, y):
        if self._ok:
            self._upload(img, x, y)
        else:
            self._photo = self.tk.PhotoImage(img.convert("RGB"))
            self._lbl.configure(image=self._photo)
            self.top.geometry("%dx%d+%d+%d" % (img.width, img.height, int(x), int(y)))
        self.visible = True

    def move(self, x, y):
        """只搬位置，不重传像素（拖动跟随时每帧调用，很轻）。"""
        if not self.visible:
            return
        if (int(x), int(y)) == self.pos:
            return
        self.pos = (int(x), int(y))
        if self._ok:
            pt_dst = wintypes.POINT(self.pos[0], self.pos[1])
            sz = wintypes.SIZE(*self.size)
            pt_src = wintypes.POINT(0, 0)
            bf = _BLENDFUNC(0, 0, 255, _AC_SRC_ALPHA)
            _u32.UpdateLayeredWindow(self._hwnd, self._screen_dc, ctypes.byref(pt_dst),
                                     ctypes.byref(sz), self._dc, ctypes.byref(pt_src), 0,
                                     ctypes.byref(bf), _ULW_ALPHA)
        else:
            self.top.geometry("%dx%d+%d+%d" % (self.size[0], self.size[1],
                                               self.pos[0], self.pos[1]))

    def move_fast(self, x, y):
        """拖动跟随专用：SetWindowPos 只挪窗口，不重传位图。

        UpdateLayeredWindow 每次都要把整张位图过一遍 DWM，拖动时一秒钟几百次会明显吃 CPU；
        拖动过程中气泡内容不变，直接挪窗口位置就够了，代价几乎为零。
        """
        if not self.visible:
            return
        if (int(x), int(y)) == self.pos:
            return
        self.pos = (int(x), int(y))
        if self._ok:
            if _u32.SetWindowPos(self._hwnd, None, self.pos[0], self.pos[1], 0, 0,
                                 _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE):
                return
        self.move(x, y)

    def hide(self):
        if not self.visible:
            return
        self.visible = False
        if self._ok:
            self.move_offscreen()
        else:
            self.top.withdraw()

    def move_offscreen(self):
        if self._ok:
            self.pos = (-4000, -4000)
            pt_dst = wintypes.POINT(-4000, -4000)
            sz = wintypes.SIZE(*self.size)
            pt_src = wintypes.POINT(0, 0)
            bf = _BLENDFUNC(0, 0, 255, _AC_SRC_ALPHA)
            _u32.UpdateLayeredWindow(self._hwnd, self._screen_dc, ctypes.byref(pt_dst),
                                     ctypes.byref(sz), self._dc, ctypes.byref(pt_src), 0,
                                     ctypes.byref(bf), _ULW_ALPHA)

    def destroy(self):
        try:
            if self._dc:
                _g32.SelectObject(self._dc, self._old)
                _g32.DeleteDC(self._dc)
                _g32.DeleteObject(self._bmp)
                self._dc = None
            if getattr(self, "_screen_dc", None):
                _u32.ReleaseDC(None, self._screen_dc)
                self._screen_dc = None
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass
        self.visible = False
