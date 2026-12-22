<h1 align="center">Intravenous 2 · Live Map</h1>

<p align="center">Keep a second-screen map of the level, player position, enemy headings and recent movement.</p>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>English</strong>
  &nbsp;·&nbsp; <a href="https://github.com/ConstantineXI-R/Intravenous2Map/archive/refs/heads/main.zip"><strong>Download ZIP</strong></a>
  &nbsp;·&nbsp; <a href="initial-map-check.png">Base map</a> · <a href="LICENSE">MIT</a>
</p>

<p align="center">
  <img src="docs/images/map.png" alt="Offline replay in the map window · Recorded units on iv2_map0 with E1 selected to show health and behavior." width="900">
</p>
<p align="center"><em>Offline replay in the map window · Recorded units on iv2_map0 with E1 selected to show health and behavior.</em></p>

## Install and start

Use **Windows, the Steam edition of Intravenous 2, 64-bit Python 3 and Tkinter**. Python 3.11 or newer is recommended. The viewer opens in a separate window and requires no game mod.

1. [Download the ZIP](https://github.com/ConstantineXI-R/Intravenous2Map/archive/refs/heads/main.zip) and extract it. Open PowerShell in the folder containing `viewer.py`.
2. Install Pillow and check the dependencies. A successful check returns to the prompt without opening a window.

```powershell
python -m pip install Pillow
.\start.cmd --check
```

3. In Steam, browse the local game files and copy the full path to `intravenous2.exe`. The viewer checks the executable path. Replace the example below with your own path.
4. Launch the game, enter a level and run both lines in **the same PowerShell window**.

```powershell
$env:INTRAVENOUS2_EXE = 'D:\SteamLibrary\steamapps\common\Intravenous 2\intravenous2.exe'
python viewer.py
```

The first connection usually takes around 10–20 seconds. You can also double-click [start.cmd](start.cmd) if your path matches the [built-in default](live_data.py) or you have set the environment variable in Windows. Close the map window to stop collecting data.

## Read the map

| On screen | Meaning |
| --- | --- |
| Blue ring marked 你 | Your position. Enable **跟随玩家** (Follow player) to stay centered. |
| Dot, arrow and trail | Enemy position, facing direction and roughly eight seconds of movement. Arrows show heading only. |
| Teal → yellow → orange → red | Calm → suspicious → alert → combat. A gray cross marks a dead unit. |
| Unit list on the right | Click for coordinates, health, motion and behavior. Filters control downed and non-hostile units. |

**Scroll** to zoom, **drag** to pan and **double-click a selected unit** to center it. Press <kbd>F</kbd> to fit the level. <kbd>Space</kbd> freezes or resumes the viewer while the game keeps running. Enable **置顶** (Always on top) to keep the window visible.

## Connection help

- **Python missing** — If `python --version` opens the Microsoft Store but `py -3 --version` works, skip the launcher that relies on `python`. Run `py -3 -m pip install Pillow`, set the game path and launch with `py -3 viewer.py`.
- **Waiting for a level** — Enter a level, verify the executable path and click **重新连接** (Reconnect). The main menu has no active level.
- **数据已过期** (Stale data) — More than two seconds have passed without an update. This can happen during a level change. The viewer retries automatically.
- **Connection fails after an update** — The tested build is **1.4.12HF3**. Changes to its LuaJIT GC64 layout can break compatibility. Check `logs/viewer.log` for errors.

<details>
<summary><strong>Data sources, screenshot and tests</strong></summary>

The viewer checks the current level's floor and wall data about every three seconds and samples units around ten times a second. It infers motion from successive samples. The readings can come from slightly different times. Doors, furniture, occlusion and vision cones have no separate rendering yet.

The screenshot replays saved unit positions on the [existing base map](initial-map-check.png) in the [actual viewer](viewer.py). The recording lacks player coordinates, so the blue player marker is absent. Raw recordings are not bundled.

The [collector](live_data.py) and [reader](memory_reader.py) use read-only process access. They do not inject code or change game files, saves or settings. The full test suite needs `lua51.dll` from the configured game directory and runs its Lua tests in an isolated VM.

```powershell
python -m unittest -v test_map.py
```

</details>
