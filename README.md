# zhihu-heike-pine
entry
直接去下zip，解压之后自己看教程
刘看山·行程协管员 —— 桌面桌宠 + 网页收藏夹。
把群通知变成待办、查时间撞车、到期催你复习知乎收藏。

直接体验
下载 `交付_刘看山桌宠.zip`，解压后双击「① 启动刘看山桌宠.bat」，
再双击「② 打开刘看山网页.bat」。详见压缩包内《使用说明.txt》。

源码结构
- pet.py — 桌宠主程序：托盘、右键菜单、动作气泡、本地 127.0.0.1:8765 同步
- pet_animate.py / pet_bubble.py — 动画帧调度与气泡渲染
- persona_data.py — 六种性格台词数据
- inject_bridge.py / build_pet.py — 网页与桌宠桥接、PyInstaller 打包
- extract_assets.py / extract_persona.py — 素材与台词提取脚本
- 网页/刘看山收藏夹.html — 单文件网页端，可独立使用

自己打包
运行 `py -3.15 _源码/build_pet.py`（需 PyInstaller、pystray、Pillow）。

数据
全部存在浏览器 localStorage 和桌宠 state.json，不上传服务器。
