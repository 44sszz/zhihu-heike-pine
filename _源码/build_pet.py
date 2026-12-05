# -*- coding: utf-8 -*-
"""把刘看山桌宠打包成独立 exe，并组装完整交付目录。
用法：py -3.15 scripts/build_pet.py
"""
import os, shutil, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "交付_刘看山桌宠")
EXE_NAME = "刘看山桌宠"

# 用系统带 tkinter 的 Python（当前解释器）打包
PY = sys.executable

def run():
    print("使用解释器:", PY)
    sep = ";" if sys.platform.startswith("win") else ":"
    cmd = [PY, "-m", "PyInstaller", "--noconsole", "--onefile",
           "--name", EXE_NAME,
           "--distpath", os.path.join(ROOT, "_dist"),
           "--workpath", os.path.join(ROOT, "_build"),
           "--specpath", os.path.join(ROOT, "_spec"),
           "--hidden-import", "pystray",
           "--hidden-import", "PIL",
           "--hidden-import", "PIL.Image",
           "--hidden-import", "PIL.ImageTk",
           "--hidden-import", "persona_data",
           "--hidden-import", "pet_animate",
           "--hidden-import", "pet_bubble",
           ]
    for item in ("assets", "dialogues.txt", "config.json"):
        p = os.path.join(ROOT, item)
        if os.path.exists(p):
            cmd += ["--add-data", p + sep + item]
    cmd.append(os.path.join(ROOT, "pet.py"))
    print("打包命令:", " ".join(cmd))
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        sys.exit("PyInstaller 打包失败")

    built = os.path.join(ROOT, "_dist", EXE_NAME + (".exe" if sys.platform.startswith("win") else ""))
    if not os.path.exists(built):
        sys.exit("未找到打包产物: " + built)

    os.makedirs(OUT, exist_ok=True)
    shutil.copy2(built, os.path.join(OUT, os.path.basename(built)))

    # 可编辑资源放到 exe 旁边
    for item in ("assets", "dialogues.txt", "config.json"):
        src = os.path.join(ROOT, item)
        dst = os.path.join(OUT, item)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        elif os.path.exists(src):
            shutil.copy2(src, dst)

    # 网页副本
    web_src = os.path.join(ROOT, "web", "刘看山收藏夹.html")
    web_dst_dir = os.path.join(OUT, "网页")
    os.makedirs(web_dst_dir, exist_ok=True)
    shutil.copy2(web_src, os.path.join(web_dst_dir, "刘看山收藏夹.html"))

    # 使用说明
    shutil.copy2(os.path.join(ROOT, "使用说明.txt"), os.path.join(OUT, "使用说明.txt"))

    # 启动脚本（直接启动 exe）
    bat = os.path.join(OUT, "① 启动刘看山桌宠.bat")
    with open(bat, "w", encoding="utf-8") as f:
        f.write('@echo off\nchcp 65001 >nul\ncd /d "%~dp0"\nstart "" "' + EXE_NAME + '.exe"\nexit\n')

    # 打开网页脚本
    bat2 = os.path.join(OUT, "② 打开刘看山网页.bat")
    with open(bat2, "w", encoding="utf-8") as f:
        f.write('@echo off\nchcp 65001 >nul\ncd /d "%~dp0"\nstart "" "网页\\刘看山收藏夹.html"\nexit\n')

    # 源码备份
    src_dir = os.path.join(OUT, "_源码")
    os.makedirs(src_dir, exist_ok=True)
    for mod in ("pet.py", "persona_data.py", "pet_animate.py", "pet_bubble.py", "pet_v1_backup.py"):
        if os.path.exists(os.path.join(ROOT, mod)):
            shutil.copy2(os.path.join(ROOT, mod), os.path.join(src_dir, mod))
    for sc in ("inject_bridge.py", "extract_persona.py", "extract_assets.py", "build_pet.py"):
        p = os.path.join(ROOT, "scripts", sc)
        if os.path.exists(p):
            shutil.copy2(p, os.path.join(src_dir, sc))

    # 清理中间产物
    for junk in ("_dist", "_build", "_spec"):
        shutil.rmtree(os.path.join(ROOT, junk), ignore_errors=True)

    print("\n✅ 交付目录:", OUT)
    print("   exe:", os.path.join(OUT, EXE_NAME + ".exe"))

if __name__ == "__main__":
    run()
