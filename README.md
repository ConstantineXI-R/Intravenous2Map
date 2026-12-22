<h1 align="center">静脉注射 2 · 实时地图</h1>

<p align="center">把关卡地图放到第二块屏幕，随时看清玩家位置、敌人朝向和最近的移动轨迹。</p>

<p align="center">
  <strong>简体中文</strong> · <a href="README.en.md">English</a>
  &nbsp;·&nbsp; <a href="https://github.com/ConstantineXI-R/Intravenous2Map/archive/refs/heads/main.zip"><strong>下载 ZIP</strong></a>
  &nbsp;·&nbsp; <a href="initial-map-check.png">查看底图</a> · <a href="LICENSE">MIT</a>
</p>

<p align="center">
  <img src="docs/images/map.png" alt="地图窗口离线回放 · iv2_map0 的历史单位记录，选中 E1 查看生命值与行为。" width="900">
</p>
<p align="center"><em>地图窗口离线回放 · iv2_map0 的历史单位记录，选中 E1 查看生命值与行为。</em></p>

## 安装与启动

需要 **Windows、Steam 版《静脉注射 2》、64 位 Python 3 和 Tkinter**。建议使用 Python 3.11 或更新版本。地图在独立窗口中显示，无需安装游戏模组。

1. [下载 ZIP](https://github.com/ConstantineXI-R/Intravenous2Map/archive/refs/heads/main.zip) 并解压，在 `viewer.py` 所在文件夹打开 PowerShell。
2. 安装 Pillow 并检查依赖。检查成功后终端会直接返回。

```powershell
python -m pip install Pillow
.\start.cmd --check
```

3. 在 Steam 中浏览游戏本地文件，复制 `intravenous2.exe` 的完整路径。程序会核对这个路径，首次使用建议显式设置。把下面的示例路径换成你的实际路径。
4. 启动游戏并进入关卡，在**同一个 PowerShell 窗口**中运行以下命令。

```powershell
$env:INTRAVENOUS2_EXE = 'D:\SteamLibrary\steamapps\common\Intravenous 2\intravenous2.exe'
python viewer.py
```

通常十几秒后会出现地图。路径与[程序默认值](live_data.py)一致，或已在 Windows 中配置好环境变量时，也可直接双击 [start.cmd](start.cmd)。关闭地图窗口即可停止采集。

## 看懂地图

| 画面 | 含义 |
| --- | --- |
| 蓝色圆环「你」 | 玩家的当前位置。勾选 **跟随玩家** 保持居中。 |
| 圆点、箭头、尾迹 | 敌人位置、朝向及最近约 8 秒的移动。箭头不表示视野范围。 |
| 青绿 → 黄 → 橙 → 红 | 平静 → 怀疑 → 警戒 → 战斗。灰色叉号表示死亡。 |
| 右侧单位列表 | 点击查看坐标、生命、移动和行为。可筛选倒地及非敌对单位。 |

**滚轮**缩放，**拖动**平移，**双击已选单位**居中。按 <kbd>F</kbd> 适应窗口，按 <kbd>Space</kbd> 冻结或恢复地图显示。暂停地图时，游戏继续运行。勾选 **置顶** 可将窗口保留在前台。

## 连接排查

- **找不到 Python**　如果 `python --version` 打开 Microsoft Store，但 `py -3 --version` 正常，请跳过依赖 `python` 命令的启动脚本。运行 `py -3 -m pip install Pillow`，设置好游戏路径后用 `py -3 viewer.py` 启动。
- **一直等待**　确认已进入关卡，检查可执行文件路径，随后点 **重新连接**。主菜单没有可用关卡数据。
- **数据已过期**　超过 2 秒未收到新数据时显示。换关期间可能短暂出现，工具会自动重试。
- **升级后无法连接**　已验证版本为 **1.4.12HF3**，依赖游戏随附的 LuaJIT GC64 布局。更新后需要重新核对。错误日志位于 `logs/viewer.log`。

<details>
<summary><strong>数据来源、截图与测试</strong></summary>

实时底图来自当前关卡的地面和墙体，约每 3 秒检查一次变化，单位状态约每秒采样 10 次。移动状态由连续采样推算。不同数据可能采自不同时刻。门、家具、视线遮挡及视野锥尚未单独绘制。

上图在[原版窗口](viewer.py)中用[已有底图](initial-map-check.png)和留存的单位坐标离线回放。历史样本不含玩家位置，因此画面里没有蓝色玩家标记。仓库未附带原始采样文件。

[采集模块](live_data.py)和[内存读取器](memory_reader.py)只读取进程，不向游戏写入或注入代码，不修改安装文件、存档或配置。完整测试需要游戏目录内的 `lua51.dll`，并在独立 Lua 虚拟机中运行。

```powershell
python -m unittest -v test_map.py
```

</details>
