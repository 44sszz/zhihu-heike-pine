# -*- coding: utf-8 -*-
"""把「桌宠双向同步桥」注入网页副本的 </script> 前。可重复运行（幂等）。"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web", "刘看山收藏夹.html")
MARK = "// ==== DESKPET_BRIDGE_V1 ===="

BRIDGE = r'''

// ==== DESKPET_BRIDGE_V1 ====
/* ============================================================
 * 桌宠双向同步桥（独立 exe 版）
 *  - 网页换装/动作 → POST 到桌宠 127.0.0.1:8765，桌面实时同步
 *  - 网页开关 → POST visible，真正控制桌宠显隐（不再需要 liukanshan 协议）
 *  - 轮询 GET /state：桌宠端右键换装/动作 → 回写网页，保持两边一致
 *  - 网页地址自动写入桌宠 siteUrl，双击桌宠即可回到本页
 * 用 rev（换装/显隐版本号）与 action.seq（动作序号）防止同步回环。
 * ========================================================== */
const PET_API = "http://127.0.0.1:8765";
const PetBridge = {
  online: false,
  lastRev: null,
  lastSeq: null,
  lastPersona: null,  // 上次同步的性格 id（网页 ↔ 桌面双向）
  booting: true,      // 启动阶段：以桌面装扮为准，不把网页本地衣服推给桌面（桌面优先）
  pushing: false,     // 正在把网页状态推向桌宠
  pulling: false,     // 正在把桌宠状态拉回网页
  seenSeq: null,      // 已在本页播放过的动作序号（避免桌面动作被网页重复推回）
  pendingActs: [],    // 本页刚发出、等待桌宠回执的动作名队列（防止动作回声）
  lastFocus: 0,       // 已处理过的「回到网页」请求序号
  timer: null,

  /** 心跳：每轮轮询带上标题与可见性，桌宠双击时据此找到本页所在窗口 */
  beat() {
    const t = encodeURIComponent((document.title || "").replace(/^🔵\s*/, ""));
    const v = document.visibilityState === "visible" ? 1 : 0;
    return this.call("/state?b=1&t=" + t + "&v=" + v);
  },

  /** 桌宠双击 → 把本页顶到前面（浏览器允许时直接切到本标签） */
  focusSelf() {
    try { window.focus(); } catch (e) {}
    if (document.visibilityState !== "visible") {
      // 后台标签不允许自我激活时，至少让标签标题闪一下，方便一眼找到
      const base = (document.title || "").replace(/^🔵\s*/, "");
      document.title = "🔵 " + base;
      setTimeout(() => { document.title = base; }, 4000);
    }
  },

  async call(path, data) {
    const opt = data
      ? { method: "POST", headers: { "Content-Type": "text/plain;charset=utf-8" }, body: JSON.stringify(data) }
      : {};
    try {
      const ctl = new AbortController();
      const to = setTimeout(() => ctl.abort(), 2500);
      const res = await fetch(PET_API + path, Object.assign({ signal: ctl.signal }, opt));
      clearTimeout(to);
      if (!res.ok) return null;
      return await res.json();
    } catch (e) { return null; }
  },

  /** 网页换装后推到桌宠 */
  pushWardrobe(w) {
    if (this.pulling) return;
    this.pushing = true;
    this.call("/state", { wardrobe: w });
    setTimeout(() => { this.pushing = false; }, 60);
  },

  /** 网页做动作后推到桌宠 */
  pushAction(name) {
    if (this.pulling || !name) return;
    // 记录本页发出的动作：桌宠执行后 seq 会变化，poll 里据此跳过回声播放
    this.pendingActs.push(name);
    if (this.pendingActs.length > 8) this.pendingActs.shift();
    this.call("/state", { action: { name: name } });
  },

  /** 网页切换性格 → 推到桌宠（桌面台词表与网页同源） */
  pushPersona(id) {
    if (this.pulling || !id) return;
    this.call("/state", { persona: id });
  },

  /** 开关：控制桌宠显隐 */
  async pushVisible(on) {
    return this.call("/state", { visible: !!on });
  },

  /** 告诉桌宠本页地址（双击回来用） */
  pushSite() {
    let url = location.href;
    // 自定义 siteUrl 优先
    try {
      const custom = (loadCfg().siteUrl || "").trim();
      if (custom) url = custom;
    } catch (e) {}
    this.call("/state", { siteUrl: url });
  },

  setOnline(on) {
    if (this.online === on) return;
    this.online = on;
    const dot = $("#desk-dot"), txt = $("#desk-text");
    if (dot) dot.className = "zh-dot" + (on ? " on" : "");
    if (txt) txt.textContent = on ? "桌面桌宠：已连接" : "桌面桌宠：未启动";
    const badge = $("#pet-link-badge");
    if (badge) { badge.textContent = on ? "● 桌面已连接" : "○ 桌面离线"; badge.className = "pet-badge " + (on ? "on" : ""); }
  },

  /** 轮询桌宠状态 */
  async poll() {
    const st = await this.beat();
    if (!st) { this.setOnline(false); return; }   // 桌宠没开
    this.setOnline(true);

    // 桌宠双击「回到网页」→ 本页自己顶到前台
    const fs = st.focusSeq || 0;
    if (fs !== this.lastFocus) {
      this.lastFocus = fs;
      if (fs > 0) this.focusSelf();
    }

    // 首次拿到状态：只记版本号，不回写（避免覆盖网页本地数据）
    if (this.lastRev === null) {
      this.lastRev = st.rev;
      this.lastSeq = (st.action && st.action.seq) || 0;
      this.seenSeq = this.lastSeq;
      return;
    }

    // 换装 / 显隐变化 → 拉回网页
    if (st.rev !== this.lastRev) {
      this.lastRev = st.rev;
      if (st.wardrobe) {
        this.pulling = true;
        try {
          const cfg = loadCfg();
          cfg.wardrobe = st.wardrobe;
          cfg.outfit = currentOutfitFrom(st.wardrobe);
          saveCfg(cfg);
          applyWardrobe(st.wardrobe);
        } finally { this.pulling = false; }
      }
      if (typeof st.visible === "boolean") {
        // 桌宠端自己改了显隐 → 同步网页开关（不反向推）
        try { setDeploy(st.visible); } catch (e) {}
      }
    }

    // 性格变化 → 静默同步到网页（不说话，网页端刚说的话不重复）
    const persona = st.persona || "default";
    if (this.lastPersona !== null && persona !== this.lastPersona) {
      this.lastPersona = persona;
      if (!this.pulling) {
        this.pulling = true;
        try { if (typeof setPersona === "function") setPersona(persona, true); } catch (e) {}
        finally { this.pulling = false; }
      }
    }

    // 动作变化 → 网页播放一次（不回推）
    const seq = (st.action && st.action.seq) || 0;
    if (seq !== this.lastSeq) {
      this.lastSeq = seq;
      const nm = st.action && st.action.name;
      // 若这个动作是本页刚推给桌宠的，消耗掉标记，不再在网页回放（防回声）
      const pi = this.pendingActs.indexOf(nm);
      if (pi >= 0) {
        this.pendingActs.splice(pi, 1);
        this.seenSeq = seq;
      } else if (nm && ACT_META[nm] && seq !== this.seenSeq) {
        // 桌宠端（右键/待机）发起的动作 → 网页跟着演一次
        this.seenSeq = seq;
        this.pulling = true;
        try { playAct(nm, ACT_META[nm].ms, ""); } finally { this.pulling = false; }
      }
    }
  },

  async start() {
    this.pushSite();
    // 启动握手：先读一次桌面状态，以桌面装扮为准（桌面先换好衣服再回网页时不被覆盖）
    const st = await this.call("/state");
    if (st && st.wardrobe) {
      this.setOnline(true);
      this.lastRev = st.rev;
      this.lastSeq = (st.action && st.action.seq) || 0;
      this.seenSeq = this.lastSeq;
      this.lastFocus = st.focusSeq || 0;   // 启动时不回放历史焦点请求
      // 把桌面当前装扮拉回网页（pulling 抑制反向推送）
      const w = st.wardrobe;
      const hasWard = WD_SLOTS.some((sl) => w[sl.key] && w[sl.key] !== "none");
      if (hasWard) {
        this.pulling = true;
        try {
          const cfg = loadCfg();
          cfg.wardrobe = w; cfg.outfit = currentOutfitFrom(w);
          saveCfg(cfg);
          applyWardrobe(w);
        } finally { this.pulling = false; }
      }
      // 桌面显隐状态为准
      if (typeof st.visible === "boolean") { try { setDeploy(st.visible); } catch (e) {} }
      // 性格：桌面有明确性格则网页跟随；桌面是默认则把网页的性格推过去
      try {
        const dp = st.persona || "default";
        if (dp !== "default") {
          this.pulling = true;
          try { setPersona(dp, true); } finally { this.pulling = false; }
          this.lastPersona = dp;
        } else {
          const wp = currentPersona();
          this.pushPersona(wp);
          this.lastPersona = wp;
        }
      } catch (e) { this.lastPersona = "default"; }
    }
    // 启动阶段结束：之后网页换装正常双向同步
    this.booting = false;
    this.poll();
    this.timer = setInterval(() => this.poll(), 1000);
  }
};

/* --- 包裹关键函数：网页操作 → 桌宠 --- */
(function wrapBridge() {
  // 换装（启动阶段 booting 时不推：桌面已换好的衣服不能被网页本地存档覆盖）
  const origApply = window.applyWardrobe;
  if (origApply) {
    window.applyWardrobe = function (w) {
      const r = origApply.apply(this, arguments);
      if (!PetBridge.pulling && !PetBridge.booting) PetBridge.pushWardrobe(w || currentWardrobe());
      return r;
    };
  }
  // 动作
  const origPlay = window.playAct;
  if (origPlay) {
    window.playAct = function (name, ms, speech) {
      const r = origPlay.apply(this, arguments);
      if (!PetBridge.pulling) PetBridge.pushAction(name);
      return r;
    };
  }
  // 性格：网页切换 → 桌宠同步（桌宠端切换时网页静默跟随，不会回推）
  const origSetPersona = window.setPersona;
  if (origSetPersona) {
    window.setPersona = function (id, quiet) {
      const r = origSetPersona.apply(this, arguments);
      if (!PetBridge.pulling && !PetBridge.booting) PetBridge.pushPersona(id);
      return r;
    };
  }

  // 开关：改成真正控制桌宠显隐
  window.toggleDeploy = async function () {
    const next = !deployOn();
    setDeploy(next);
    if (next) {
      playAct("cheer", 1600, pl("deploy.cheer", "好耶！我这就去桌面 🎉"));
      setStatus("正在把刘看山放到桌面…", "info");
      const ok = await PetBridge.pushVisible(true);
      if (ok) {
        PetBridge.pushSite();
        PetBridge.setOnline(true);
        setStatus("刘看山已站到桌面，双击它可以回到这里", "ok");
        showSpeech(pl("deploy.on", "我到桌面上啦～双击我就能回来"));
      } else {
        setStatus("桌宠没启动：双击「启动刘看山桌宠.bat」一次即可", "err");
        showSpeech(pl("deploy.fail", "先双击运行一次 刘看山桌宠 哦"), true);
        showPetGuide();
      }
    } else {
      playAct("wave", 1300, pl("deploy.off", "那我先待在页面里～"));
      await PetBridge.pushVisible(false);
      setStatus("已收起桌面的刘看山", "info");
    }
  };

  window.showPetGuide = function () {
    const hint = $("#desk-hint");
    if (hint) {
      hint.innerHTML = '桌宠还没启动：双击文件夹里的 <b>启动刘看山桌宠.bat</b>（或 exe）一次，' +
        '之后开关、换装、动作都会实时同步到桌面。<br />桌面上<b>双击</b>刘看山回到本页，' +
        '<b>右键</b>可以换衣服、做动作、隐藏或退出。';
    }
  };

  // 页面关闭时不必特殊处理：桌宠是独立进程，关页不影响它
})();

/* --- 启动桥接（等主程序 init 完成后） --- */
(function bootBridge() {
  // 在部署卡片顶部加一个连接状态徽标
  function addBadge() {
    if ($("#pet-link-badge")) return;
    const anchor = $("#desk-hint");
    if (!anchor || !anchor.parentNode) return;
    const b = document.createElement("div");
    b.id = "pet-link-badge";
    b.className = "pet-badge";
    b.textContent = "○ 桌面离线";
    anchor.parentNode.insertBefore(b, anchor);
  }
  function boot() {
    addBadge();
    PetBridge.start();
    window.addEventListener("beforeunload", () => PetBridge.pushSite());
    // 关页/离开时告诉桌宠「网页已关」，这样下次双击会直接新开而不是去找不存在的窗口
    const bye = () => {
      try { navigator.sendBeacon(PET_API + "/state?bye=1", ""); } catch (e) {}
    };
    window.addEventListener("pagehide", bye);
    window.addEventListener("beforeunload", bye);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => setTimeout(boot, 400));
  else setTimeout(boot, 400);
})();

'''

def main():
    with open(WEB, encoding="utf-8") as f:
        html = f.read()
    if MARK in html:
        # 已注入过：用新版桥接整体替换旧块（从 MARK 到其后的第一个 </script>）
        start = html.index(MARK)
        end = html.find("</script>", start)
        if end < 0:
            raise RuntimeError("旧桥接块结尾异常")
        html = html[:start] + BRIDGE.lstrip("\n") + html[end:]
        with open(WEB, "w", encoding="utf-8") as f:
            f.write(html)
        print("桥接代码已更新（替换旧块）:", WEB)
        return
    idx = html.rfind("</script>")
    if idx < 0:
        raise RuntimeError("未找到 </script>")
    html = html[:idx] + BRIDGE + "\n" + html[idx:]
    with open(WEB, "w", encoding="utf-8") as f:
        f.write(html)
    print("桥接代码注入完成:", WEB)

if __name__ == "__main__":
    main()
