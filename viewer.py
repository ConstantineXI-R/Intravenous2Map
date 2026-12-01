"""Standalone native map window. All game access remains read-only."""
from __future__ import annotations

from collections import deque
import logging
from logging.handlers import RotatingFileHandler
import math
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

from live_data import Connection, ALERT_NAMES
from memory_reader import game_pid

ROOT = Path(__file__).resolve().parent
BG = '#0d1520'
PANEL = '#141f2d'
TEXT = '#e6edf5'
MUTED = '#8e9fb3'
COLORS = {1: '#67c9b1', 2: '#f1ce62', 3: '#ff9a56', 4: '#ff5c70'}
STATE_NAMES = {
    'goon_idle': '巡逻 / 空闲', 'goon_alert': '警戒', 'goon_combat': '交战',
    'goon_choked': '被勒住', 'goon_dead': '死亡', 'goon_subdued': '被制服',
    'goon_suspicion': '调查异常', 'goon_look_around': '环顾',
    'pedestrian_idle_neutral': '平民 / 空闲',
}


class Viewport:
    def __init__(self):
        self.scale = 0.2
        self.cx = 1600.0
        self.cy = 2400.0
        self.width = 800
        self.height = 700

    def screen(self, x, y):
        return ((x - self.cx) * self.scale + self.width / 2,
                (y - self.cy) * self.scale + self.height / 2)

    def world(self, x, y):
        return ((x - self.width / 2) / self.scale + self.cx,
                (y - self.height / 2) / self.scale + self.cy)

    def fit(self, bounds):
        x0, y0, x1, y1 = bounds
        self.cx, self.cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.scale = max(0.02, min((self.width - 72) / max(1, x1 - x0),
                                   (self.height - 72) / max(1, y1 - y0)))

    def zoom(self, factor, x, y):
        anchor = self.world(x, y)
        self.scale = max(0.02, min(4.0, self.scale * factor))
        self.cx = anchor[0] - (x - self.width / 2) / self.scale
        self.cy = anchor[1] - (y - self.height / 2) / self.scale


class Collector(threading.Thread):
    def __init__(self, output, stop, reconnect):
        super().__init__(daemon=True, name='ReadOnlyGameCollector')
        self.output, self.stop, self.reconnect = output, stop, reconnect
        self.conn = Connection()
        self.last_status = None

    def publish(self, kind, value):
        # Keep geometry updates: dropping them could leave actors without a map.
        # The viewer drains this queue at 30 Hz while the producer runs at 10 Hz.
        try: self.output.put_nowait((kind, value))
        except queue.Full:
            try: self.output.get_nowait()
            except queue.Empty: pass
            self.output.put_nowait((kind, value))

    def status(self, text):
        if text != self.last_status:
            self.publish('status', text); self.last_status = text

    def run(self):
        failures = 0
        last_pid_check = 0
        try:
            while not self.stop.is_set():
                started = time.monotonic()
                if self.reconnect.is_set():
                    self.reconnect.clear(); self.conn.close()
                    self.publish('reset', None)
                try:
                    if self.conn.mem is None:
                        if not game_pid():
                            self.status('等待启动静脉注射 2')
                            self.stop.wait(1.5); continue
                        self.status('正在连接游戏，首次定位约需十几秒…')
                        if not self.conn.connect(self.stop):
                            self.status('等待游戏完成加载…')
                            self.stop.wait(2); continue
                        failures = 0
                    if started - last_pid_check > 1:
                        last_pid_check = started
                        if game_pid() != self.conn.connected_pid:
                            self.conn.close(); self.publish('reset', None); continue
                    packet = self.conn.poll()
                    if packet is None:
                        self.publish('reset', None)
                        self.status('已连接 · 等待进入关卡')
                        self.stop.wait(0.5); continue
                    self.last_status = None
                    # Each packet retains its map reference, including after UI lag.
                    packet['geometry'] = self.conn.geometry
                    self.publish('data', packet)
                    failures = 0
                except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
                    failures += 1
                    logging.warning('Read attempt failed: %s', exc)
                    self.status('关卡数据暂不可用，正在恢复连接…')
                    if failures >= 3:
                        self.conn.close(); self.publish('reset', None)
                        self.stop.wait(1)
                self.stop.wait(max(0.01, 0.1 - (time.monotonic() - started)))
        except Exception:
            logging.exception('Collector stopped unexpectedly')
            self.status('读取已停止，请点“重新连接”或重开地图窗口')
        finally:
            self.conn.close()


class MapViewer:
    def __init__(self, root):
        self.root = root
        root.title('静脉注射 2 · 实时地图')
        root.geometry('1180x880')
        root.minsize(850, 600)
        root.configure(bg=BG)
        self.stop = threading.Event()
        self.reconnect_event = threading.Event()
        self.messages = queue.Queue(maxsize=120)
        self.collector = Collector(self.messages, self.stop, self.reconnect_event)
        self.view = Viewport()
        self.geometry = None
        self.map_key = None
        self.frame = None
        self.latest_packet = None
        self.trails = {}
        self.selected = None
        self.item_actors = {}
        self.arrivals = deque(maxlen=30)
        self.paused = False
        self.drag_at = None
        self.drag_moved = False
        self.bg_photo = None
        self.bg_dirty = True
        self.last_table_draw = 0
        self.last_background = 0
        self.labels = tk.BooleanVar(value=True)
        self.trail_enabled = tk.BooleanVar(value=True)
        self.show_non_enemies = tk.BooleanVar(value=False)
        self.show_down = tk.BooleanVar(value=True)
        self.follow = tk.BooleanVar(value=False)
        self.topmost = tk.BooleanVar(value=False)
        self._style()
        self._build()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.bind('<space>', lambda e: self.toggle_pause())
        root.bind('<f>', lambda e: self.fit())
        root.bind('<F>', lambda e: self.fit())
        self.collector.start()
        root.after(33, self.tick)

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.', background=PANEL, foreground=TEXT,
                        font=('Microsoft YaHei UI', 10))
        style.configure('TButton', padding=(10, 7), background='#223247', borderwidth=0)
        style.map('TButton', background=[('active', '#314963')])
        style.configure('TCheckbutton', background=BG, foreground=MUTED)
        style.map('TCheckbutton', background=[('active', BG)], foreground=[('active', TEXT)])
        style.configure('Treeview', background=PANEL, fieldbackground=PANEL,
                        foreground=TEXT, borderwidth=0, rowheight=30)
        style.configure('Treeview.Heading', background='#1d2c3f', foreground=MUTED,
                        padding=7, font=('Microsoft YaHei UI', 9))
        style.map('Treeview', background=[('selected', '#29465f')])

    def _label(self, parent, text, size=10, fg=TEXT, **kwargs):
        return tk.Label(parent, text=text, bg=parent.cget('bg'), fg=fg,
                        font=('Microsoft YaHei UI', size), **kwargs)

    def _build(self):
        top = tk.Frame(self.root, bg=BG, padx=20, pady=14)
        top.pack(fill='x')
        self._label(top, 'INTRAVENOUS 2', 17).pack(side='left')
        self._label(top, '实时战术地图', 11, MUTED, padx=14).pack(side='left')
        self.connection_label = self._label(top, '正在连接…', 10, '#f1ce62')
        self.connection_label.pack(side='right')
        tools = tk.Frame(self.root, bg=BG, padx=18, pady=3)
        tools.pack(fill='x')
        ttk.Button(tools, text='适应窗口  F', command=self.fit).pack(side='left', padx=(0, 7))
        self.pause_button = ttk.Button(tools, text='暂停显示', command=self.toggle_pause)
        self.pause_button.pack(side='left', padx=(0, 7))
        ttk.Button(tools, text='重新连接', command=self.reconnect).pack(side='left', padx=(0, 14))
        for text, var, callback in [
            ('跟随玩家', self.follow, self.follow_changed),
            ('轨迹', self.trail_enabled, self.draw),
            ('标签', self.labels, self.draw),
            ('倒地单位', self.show_down, self.refresh_filters),
            ('非敌对单位', self.show_non_enemies, self.refresh_filters),
            ('置顶', self.topmost, self.set_topmost),
        ]:
            ttk.Checkbutton(tools, text=text, variable=var, command=callback).pack(side='left', padx=5)
        content = tk.Frame(self.root, bg=BG, padx=18, pady=12)
        content.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(content, bg='#0a111b', highlightthickness=1,
                                highlightbackground='#233348', bd=0)
        self.canvas.pack(side='left', fill='both', expand=True)
        self.canvas.bind('<Configure>', self.resize)
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.canvas.bind('<ButtonPress-1>', self.drag_start)
        self.canvas.bind('<B1-Motion>', self.drag_move)
        self.canvas.bind('<ButtonRelease-1>', self.drag_end)
        self.canvas.bind('<Double-Button-1>', self.center_selected)
        side = tk.Frame(content, bg=PANEL, width=284, padx=14, pady=14)
        side.pack(side='right', fill='y', padx=(12, 0))
        side.pack_propagate(False)
        self.map_label = self._label(side, '等待关卡', 13, anchor='w')
        self.map_label.pack(fill='x')
        self.count_label = self._label(side, '敌人 —', 10, MUTED, anchor='w', pady=8)
        self.count_label.pack(fill='x')
        self.tree = ttk.Treeview(side, columns=('id', 'status', 'move'), show='headings', selectmode='browse')
        for col, title, width in [('id', '单位', 70), ('status', '状态', 94), ('move', '移动', 50)]:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, minwidth=40, stretch=True, anchor='w')
        self.tree.pack(fill='both', expand=True, pady=(0, 12))
        self.tree.bind('<<TreeviewSelect>>', self.select_row)
        for n, c in COLORS.items(): self.tree.tag_configure(str(n), foreground=c)
        self.tree.tag_configure('down', foreground='#7f8b9c')
        self.details = self._label(side, '点击地图上的单位\n查看坐标、警戒与行为。', 10, MUTED,
                                   justify='left', anchor='nw', wraplength=250)
        self.details.pack(fill='x', pady=7)
        bottom = tk.Frame(self.root, bg=BG, padx=20, pady=8)
        bottom.pack(fill='x')
        for text, color in [('● 玩家', '#76bcff'), ('● 平静', COLORS[1]), ('● 怀疑', COLORS[2]),
                            ('● 警戒', COLORS[3]), ('● 战斗', COLORS[4]), ('× 死亡 / 倒地', '#8693a5')]:
            self._label(bottom, text, 9, color).pack(side='left', padx=(0, 15))
        self.metrics = self._label(bottom, '等待数据', 9, MUTED)
        self.metrics.pack(side='right')
        self._label(self.root, '滚轮缩放 · 拖动平移 · 双击单位居中 · 空格仅暂停地图显示', 9, MUTED,
                    pady=5).pack(fill='x')

    def visible(self, a):
        if not self.show_non_enemies.get() and a.get('enemy') is not True: return False
        if not self.show_down.get() and (a.get('dead') or a.get('unconscious')): return False
        return isinstance(a.get('x'), (int, float)) and isinstance(a.get('y'), (int, float))

    def short_id(self, a):
        ident = str(a.get('id', '?'))
        if ident.startswith('goon_u_'): return 'E' + ident[7:]
        return ident[-12:]

    def status_text(self, a):
        if a.get('dead'): return '死亡'
        if a.get('unconscious'): return '昏迷 / 制服'
        return a.get('alert_name', '未知')

    def tick(self):
        if self.stop.is_set(): return
        newest = None
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == 'data':
                    # Preserve geometry even if several frames arrived together.
                    if value['geometry'] is not None and value['geometry'] is not self.geometry:
                        self.geometry = value['geometry']; self.bg_dirty = True
                    newest = value
                elif kind == 'status':
                    self.connection_label.configure(text=value, fg='#f1ce62')
                elif kind == 'reset':
                    newest = None
                    self.frame = None; self.latest_packet = None
                    self.geometry = None; self.map_key = None
                    self.trails.clear(); self.arrivals.clear()
                    self.bg_dirty = True
                    self.tree.delete(*self.tree.get_children())
                    self.map_label.configure(text='等待关卡')
                    self.count_label.configure(text='敌人 —')
                    self.metrics.configure(text='等待数据')
                    self.draw()
        except queue.Empty:
            pass
        if newest:
            if newest['map_key'] != self.map_key:
                self.map_key = newest['map_key']
                if self.paused: self.frame = None
                self.trails.clear(); self.selected = None; self.arrivals.clear()
                if self.geometry: self.view.fit(self.geometry.content_bounds)
                self.bg_dirty = True
            self.latest_packet = newest
            self.arrivals.append(time.monotonic())
            self.connection_label.configure(text='显示已暂停' if self.paused else '● 实时连接',
                                             fg='#f1ce62' if self.paused else '#67c9b1')
            if not self.paused: self.apply_frame(newest['frame'])
        if self.latest_packet:
            age = time.monotonic() - self.latest_packet['frame']['received_at']
            if age > 2:
                self.connection_label.configure(text=f'数据已过期 · {age:.0f} 秒', fg=COLORS[4])
        self.root.after(33, self.tick)

    def apply_frame(self, frame):
        self.frame = frame
        now = frame['received_at']
        active = set()
        for a in frame['actors']:
            ident = a['id']; active.add(ident)
            points = self.trails.setdefault(ident, deque(maxlen=90))
            if not a.get('dead') and all(isinstance(a.get(k), (int, float)) for k in ('x', 'y')):
                if not points or math.hypot(points[-1][1] - a['x'], points[-1][2] - a['y']) > 1:
                    points.append((now, a['x'], a['y']))
            while points and now - points[0][0] > 8: points.popleft()
        for ident in list(self.trails):
            if ident not in active: del self.trails[ident]
        player = frame.get('player')
        if self.follow.get() and player:
            if (self.view.cx, self.view.cy) != (player['x'], player['y']):
                self.view.cx, self.view.cy = player['x'], player['y']
                self.bg_dirty = True
        self.map_label.configure(text=str(frame['map'].get('mapID', '当前关卡')))
        enemies = [a for a in frame['actors'] if a.get('enemy') is True]
        living = sum(not a.get('dead') and not a.get('unconscious') for a in enemies)
        alerted = sum(not a.get('dead') and (a.get('alertness_id') or 0) >= 2 for a in enemies)
        self.count_label.configure(text=f'敌人 {living} 存活 / {len(enemies)} 总计    警觉 {alerted}')
        hz = ((len(self.arrivals) - 1) / (self.arrivals[-1] - self.arrivals[0])
              if len(self.arrivals) > 1 and self.arrivals[-1] > self.arrivals[0] else 0)
        self.metrics.configure(text=f'{hz:.1f} 次/秒 · 读取 {frame["read_ms"]:.0f} ms')
        self.draw()
        if now - self.last_table_draw > 0.35:
            self.update_table(); self.last_table_draw = now
        self.update_details()

    def background(self):
        if not self.geometry: return
        w, h = max(1, self.view.width), max(1, self.view.height)
        left, top = self.view.world(0, 0)
        factor_x = self.geometry.image.width / self.geometry.world_width
        factor_y = self.geometry.image.height / self.geometry.world_height
        transform = (factor_x / self.view.scale, 0, left * factor_x,
                     0, factor_y / self.view.scale, top * factor_y)
        image = self.geometry.image.transform((w, h), Image.Transform.AFFINE, transform,
                                               resample=Image.Resampling.NEAREST,
                                               fillcolor=(10, 17, 27))
        self.bg_photo = ImageTk.PhotoImage(image)
        self.canvas.delete('background')
        self.canvas.create_image(0, 0, image=self.bg_photo, anchor='nw', tags='background')
        self.canvas.tag_lower('background')
        self.bg_dirty = False

    def draw(self):
        self.canvas.delete('actors')
        if self.bg_dirty:
            if self.geometry: self.background()
            else: self.canvas.delete('background')
        if not self.frame or not self.geometry:
            self.canvas.create_text(self.view.width / 2, self.view.height / 2,
                                    text='等待游戏关卡数据\n\n连接后将自动显示地图', fill=MUTED,
                                    font=('Microsoft YaHei UI', 13), justify='center', tags='actors')
            return
        self.item_actors.clear()
        for a in self.frame['actors']:
            if not self.visible(a): continue
            x, y = self.view.screen(a['x'], a['y'])
            if not (-30 <= x <= self.view.width + 30 and -30 <= y <= self.view.height + 30): continue
            dead, subdued = a.get('dead'), a.get('unconscious')
            color = '#7b8798' if dead or subdued else COLORS.get(a.get('alertness_id'), '#9ca8b9')
            if a.get('enemy') is False: color = '#c3b4e7'
            points = self.trails.get(a['id'], [])
            if self.trail_enabled.get() and not dead and len(points) > 1:
                flat = []
                for _, px, py in points: flat.extend(self.view.screen(px, py))
                self.canvas.create_line(*flat, fill='#3c5966', width=1.5, tags='actors')
            if a['id'] == self.selected:
                self.canvas.create_oval(x - 11, y - 11, x + 11, y + 11,
                                        outline='#f4f8ff', width=2, tags='actors')
            if dead:
                self.canvas.create_line(x - 4, y - 4, x + 4, y + 4, fill=color, width=2, tags='actors')
                item = self.canvas.create_line(x - 4, y + 4, x + 4, y - 4, fill=color, width=2, tags='actors')
            else:
                angle = math.radians(a.get('view_angle') or 0)
                length = 19 if not subdued else 10
                self.canvas.create_line(x, y, x + math.cos(angle) * length,
                                        y + math.sin(angle) * length, fill=color, width=2,
                                        arrow='last', arrowshape=(5, 6, 3), tags='actors')
                item = self.canvas.create_oval(x - 4.5, y - 4.5, x + 4.5, y + 4.5,
                                               fill=color, outline=BG, width=1, tags='actors')
            self.item_actors[item] = a['id']
            if self.labels.get():
                self.canvas.create_text(x + 9, y - 9, text=self.short_id(a), fill=color,
                                        font=('Segoe UI', 9), anchor='sw', tags='actors')
        player = self.frame.get('player')
        if player:
            x, y = self.view.screen(player['x'], player['y'])
            self.canvas.create_oval(x - 11, y - 11, x + 11, y + 11,
                                    fill='#163759', outline='#76bcff', width=2, tags='actors')
            self.canvas.create_polygon(x, y - 6, x + 5, y + 4, x, y + 1,
                                        x - 5, y + 4, fill='#b9dcff', tags='actors')
            self.canvas.create_text(x + 15, y, text='你', fill='#b9dcff', anchor='w',
                                    font=('Microsoft YaHei UI', 10), tags='actors')
        self.canvas.create_text(14, 14, text=f'{self.geometry.walls:,} 格墙体 / 障碍', fill=MUTED,
                                anchor='nw', font=('Microsoft YaHei UI', 9), tags='actors')

    def update_table(self):
        if not self.frame: return
        actors = [a for a in self.frame['actors'] if self.visible(a)]
        actors.sort(key=lambda a: (bool(a.get('dead')), -(a.get('alertness_id') or 0), str(a['id'])))
        ids = set()
        for i, a in enumerate(actors):
            ident = str(a['id']); ids.add(ident)
            move = '—' if a.get('dead') else ('移动' if a.get('moving') else '静止')
            values = (self.short_id(a), self.status_text(a), move)
            tags = ('down',) if a.get('dead') or a.get('unconscious') else (str(int(a.get('alertness_id') or 0)),)
            if self.tree.exists(ident): self.tree.item(ident, values=values, tags=tags)
            else: self.tree.insert('', 'end', iid=ident, values=values, tags=tags)
            self.tree.move(ident, '', i)
        for ident in self.tree.get_children():
            if ident not in ids: self.tree.delete(ident)

    def update_details(self):
        if not self.frame or not self.selected: return
        actor = next((a for a in self.frame['actors'] if a['id'] == self.selected), None)
        if not actor: return
        behavior = STATE_NAMES.get(actor.get('state'), actor.get('state') or '未知')
        health = actor.get('health')
        hp = f'{health:.0f}' if isinstance(health, (int, float)) else '—'
        speed = actor.get('speed')
        moving = '等待下一帧' if actor.get('moving') is None else ('移动中' if actor['moving'] else '静止')
        self.details.configure(text=f'{self.short_id(actor)}  ·  {self.status_text(actor)}\n'
                               f'坐标  {actor["x"]:.0f}, {actor["y"]:.0f}\n'
                               f'生命  {hp}    {moving}\n行为  {behavior}')

    def refresh_filters(self):
        self.update_table(); self.draw()

    def select_row(self, event=None):
        chosen = self.tree.selection()
        if chosen: self.selected = chosen[0]
        self.update_details(); self.draw()

    def resize(self, event):
        self.view.width, self.view.height = event.width, event.height
        self.bg_dirty = True; self.draw()

    def fit(self):
        if self.geometry:
            self.follow.set(False)
            self.view.fit(self.geometry.content_bounds)
            self.bg_dirty = True; self.draw()

    def follow_changed(self):
        if self.follow.get() and self.frame and self.frame.get('player'):
            p = self.frame['player']
            self.view.cx, self.view.cy = p['x'], p['y']
            self.bg_dirty = True; self.draw()

    def wheel(self, event):
        self.follow.set(False)
        self.view.zoom(1.2 ** (event.delta / 120), event.x, event.y)
        self.bg_dirty = True; self.draw()

    def drag_start(self, event):
        self.drag_at = (event.x, event.y, self.view.cx, self.view.cy)
        self.drag_moved = False

    def drag_move(self, event):
        if self.drag_at:
            x, y, cx, cy = self.drag_at
            if math.hypot(event.x - x, event.y - y) > 3:
                self.drag_moved = True; self.follow.set(False)
                self.view.cx = cx - (event.x - x) / self.view.scale
                self.view.cy = cy - (event.y - y) / self.view.scale
                self.bg_dirty = True; self.draw()

    def drag_end(self, event):
        if not self.drag_moved and self.frame:
            nearest = None
            for a in self.frame['actors']:
                if not self.visible(a): continue
                x, y = self.view.screen(a['x'], a['y'])
                dist = math.hypot(x - event.x, y - event.y)
                if dist < 18 and (nearest is None or dist < nearest[0]): nearest = (dist, a)
            if nearest:
                self.selected = nearest[1]['id']
                if self.tree.exists(self.selected):
                    self.tree.selection_set(self.selected); self.tree.see(self.selected)
                self.update_details(); self.draw()
        self.drag_at = None

    def center_selected(self, event=None):
        if self.frame and self.selected:
            a = next((a for a in self.frame['actors'] if a['id'] == self.selected), None)
            if a:
                self.follow.set(False)
                self.view.cx, self.view.cy = a['x'], a['y']
                self.view.scale = max(0.5, self.view.scale)
                self.bg_dirty = True; self.draw()

    def toggle_pause(self):
        self.paused = not self.paused
        self.pause_button.configure(text='继续显示' if self.paused else '暂停显示')
        self.connection_label.configure(text='显示已暂停' if self.paused else ('● 实时连接' if self.latest_packet else '等待连接…'),
                                         fg='#f1ce62' if self.paused else '#67c9b1')
        if not self.paused and self.latest_packet:
            self.apply_frame(self.latest_packet['frame'])

    def reconnect(self):
        if self.collector.is_alive():
            self.reconnect_event.set()
        else:
            self.collector = Collector(self.messages, self.stop, self.reconnect_event)
            self.collector.start()
        self.connection_label.configure(text='正在重新连接…', fg='#f1ce62')

    def set_topmost(self):
        self.root.attributes('-topmost', self.topmost.get())

    def close(self):
        self.stop.set()
        self.root.destroy()


def main():
    logs = ROOT / 'logs'; logs.mkdir(exist_ok=True)
    handler = RotatingFileHandler(logs / 'viewer.log', maxBytes=500000, backupCount=2, encoding='utf-8')
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format='%(asctime)s %(levelname)s %(message)s')
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    root = tk.Tk()
    app = MapViewer(root)
    root.mainloop()


if __name__ == '__main__': main()
