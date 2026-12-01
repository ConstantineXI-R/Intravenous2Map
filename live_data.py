"""Read-only game connection and map extraction for Intravenous 2."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import math
import os
import re
import struct
import threading
import time

from PIL import Image

from memory_reader import (
    Memory, PTR_MASK, TAG_MASK, TAG_STRING, TAG_TABLE, game_pid,
    sample, table_ptr,
)

GAME_EXE = Path(os.environ.get(
    'INTRAVENOUS2_EXE',
    r'D:\ProgramFiles\Steam\steamapps\common\Intravenous 2\intravenous2.exe',
))
ALERT_NAMES = {1: '平静', 2: '怀疑', 3: '警戒', 4: '战斗'}
TILE_STRIDE = 112  # floor_structure: 13 doubles, unsigned char, bool, padding.


@dataclass
class MapGeometry:
    key: tuple
    image: Image.Image
    world_width: float
    world_height: float
    content_bounds: tuple[float, float, float, float]
    walls: int
    doors: list[dict]


def discover_game(mem: Memory, stop: threading.Event | None = None):
    """Locate _G.game. Reading its live worldObject follows level changes."""
    regions = mem.regions()
    seeds = set()
    for base, data in mem.chunks(regions):
        if stop and stop.is_set(): return None
        start = 0
        while True:
            i = data.find(b'game\0', start)
            if i < 0: break
            start = i + 1
            if i >= 24 and data[i - 15] == 4 and struct.unpack_from('<I', data, i - 4)[0] == 4:
                seeds.add(base + i - 24)
    if not seeds: return None
    pattern = re.compile(b'|'.join(re.escape(struct.pack('<Q', TAG_STRING | p)) for p in seeds))
    seen = set()
    fallback = None
    for base, data in mem.chunks(regions):
        if stop and stop.is_set(): return None
        for match in pattern.finditer(data):
            i = match.start()
            if i < 8: continue
            value = struct.unpack_from('<Q', data, i - 8)[0]
            if value & TAG_MASK != TAG_TABLE: continue
            ptr = value & PTR_MASK
            if ptr in seen: continue
            seen.add(ptr)
            try:
                fields = mem.table(ptr, False, wanted={'worldObject', 'playerActor', 'enabledModules', 'EVENTS'})
                world = table_ptr(fields.get('worldObject'))
                if world:
                    w = mem.table(world, False, wanted={'npcs', 'floorTileGrid'})
                    if table_ptr(w.get('npcs')) and table_ptr(w.get('floorTileGrid')):
                        return ptr
                if table_ptr(fields.get('enabledModules')) and table_ptr(fields.get('EVENTS')):
                    fallback = ptr
            except (OSError, ValueError, TypeError):
                continue
    return fallback


def actor_snapshot(mem, ptr):
    if not ptr: return None
    a = mem.table(ptr, False, wanted={'id', 'x', 'y', 'viewAngle', 'health', 'dead'})
    if not all(isinstance(a.get(k), (int, float)) and math.isfinite(a[k]) for k in ('x', 'y')):
        return None
    return {'id': a.get('id', 'player'), 'x': a['x'], 'y': a['y'],
            'view_angle': a.get('viewAngle', 0), 'health': a.get('health'), 'dead': a.get('dead')}


def geometry_from_tiles(raw, width, height, tile_w, tile_h, key, doors=None):
    """Render actual floor IDs and wall IDs. Grid uses a padded (w+1) row."""
    cols, rows = width + 1, height + 1
    if len(raw) != cols * rows * TILE_STRIDE:
        raise ValueError('Tile buffer size mismatch')
    floors, walls = [], []
    for i in range(cols * rows):
        floor, wall = struct.unpack_from('<dd', raw, i * TILE_STRIDE)
        if not all(math.isfinite(v) and 0 <= v <= 1000000 for v in (floor, wall)):
            raise ValueError('Unsupported floor_structure layout')
        floors.append(int(floor)); walls.append(int(wall))
    counts = Counter(floors)
    common = [x for x, _ in counts.most_common(3) if x]
    pixels = []
    for floor, wall in zip(floors, walls):
        if wall:
            color = (146, 163, 178)
        elif not floor:
            color = (15, 24, 34)
        elif floor in common[:1]:
            color = (32, 47, 51)
        elif floor in common[1:]:
            color = (40, 49, 62)
        else:
            n = (floor * 17) % 9
            color = (44 + n, 53 + n, 65 + n)
        pixels.append(color)
    image = Image.new('RGB', (cols, rows))
    image.putdata(pixels)
    occupied = [(i % cols, i // cols) for i, value in enumerate(walls) if value]
    if occupied:
        x0 = max(0, min(x for x, y in occupied) * tile_w - 160)
        y0 = max(0, min(y for x, y in occupied) * tile_h - 160)
        x1 = min(cols * tile_w, (max(x for x, y in occupied) + 1) * tile_w + 160)
        y1 = min(rows * tile_h, (max(y for x, y in occupied) + 1) * tile_h + 160)
    else:
        x0, y0, x1, y1 = 0, 0, cols * tile_w, rows * tile_h
    return MapGeometry(key, image, cols * tile_w, rows * tile_h,
                       (x0, y0, x1, y1), sum(bool(x) for x in walls), doors or [])


def read_geometry(mem, world, key):
    w = mem.table(world, False, wanted={'floorTileGrid', 'objectsByClass'})
    grid = mem.table(table_ptr(w['floorTileGrid']), False,
                     wanted={'tiles', 'gridWidth', 'gridHeight', 'tileWidth', 'tileHeight', '_gridWidth'})
    width, height = int(grid['gridWidth']), int(grid['gridHeight'])
    if not 1 <= width <= 4096 or not 1 <= height <= 4096:
        raise ValueError('Invalid map dimensions')
    if int(grid['_gridWidth']) != width + 1:
        raise ValueError('Unsupported tile indexing')
    value = grid['tiles']
    if not isinstance(value, dict) or value.get('tag') != '0xfffa800000000000':
        raise ValueError('Unsupported tile array')
    count = (width + 1) * (height + 1)
    if count * TILE_STRIDE > 64 * 1024 * 1024:
        raise ValueError('Map tile data exceeds supported size')
    header = mem.read(value['pointer'], 16)
    if header[9] != 10:
        raise ValueError('Invalid LuaJIT cdata header')
    raw = mem.read(value['pointer'] + 16, count * TILE_STRIDE)
    return geometry_from_tiles(raw, width, height, float(grid['tileWidth']),
                               float(grid['tileHeight']), key)


class Connection:
    def __init__(self):
        self.mem = None
        self.game = None
        self.world = None
        self.geometry = None
        self.previous = {}
        self.previous_time = None
        self.connected_pid = None
        self.geometry_read_at = 0

    def close(self):
        if self.mem: self.mem.close()
        self.mem = self.game = self.world = self.geometry = self.connected_pid = None
        self.previous.clear(); self.previous_time = None
        self.geometry_read_at = 0

    def connect(self, stop=None):
        pid = game_pid()
        if not pid: return False
        self.close()
        mem = Memory(pid)
        if Path(mem.image_path).resolve() != GAME_EXE.resolve():
            mem.close()
            raise RuntimeError('读取目标不是配置的静脉注射 2 程序')
        self.mem = mem
        self.game = discover_game(mem, stop)
        if not self.game:
            self.close(); return False
        self.connected_pid = pid
        return True

    def poll(self):
        start = time.monotonic()
        roots = self.mem.table(self.game, False, wanted={'worldObject', 'playerActor'})
        world = table_ptr(roots.get('worldObject'))
        if not world:
            self.world = None; self.geometry = None
            self.previous.clear(); self.previous_time = None
            return None
        changed = world != self.world
        if changed:
            self.mem.string_cache.clear()
            self.previous.clear(); self.previous_time = None
            self.geometry = None
        frame = sample(self.mem, world)
        # Verify the game's active world did not change during this read.
        after = table_ptr(self.mem.table(self.game, False, wanted={'worldObject'}).get('worldObject'))
        if after != world: raise ValueError('关卡正在切换')
        key = (self.connected_pid, world, frame['map'].get('mapID'))
        if self.geometry is None or self.geometry.key != key or start - self.geometry_read_at > 3:
            refreshed = read_geometry(self.mem, world, key)
            if (self.geometry is None or self.geometry.key != key or
                    refreshed.image.tobytes() != self.geometry.image.tobytes()):
                self.geometry = refreshed
                changed = True
            self.geometry_read_at = time.monotonic()
        after = table_ptr(self.mem.table(self.game, False, wanted={'worldObject'}).get('worldObject'))
        if after != world: raise ValueError('关卡正在切换')
        self.world = world
        frame['player'] = actor_snapshot(self.mem, table_ptr(roots.get('playerActor')))
        now = time.monotonic()
        dt = now - self.previous_time if self.previous_time else None
        current = {}
        for a in frame['actors']:
            ident = (a['address'], a['id'])
            old = self.previous.get(ident)
            a['moving'] = None
            a['speed'] = None
            if old and dt and 0 < dt < 2:
                distance = math.hypot(a['x'] - old['x'], a['y'] - old['y'])
                a['moving'] = distance > 0.05
                a['speed'] = distance / dt
            a['alert_name'] = ALERT_NAMES.get(a.get('alertness_id'), '未知')
            a['dead'] = bool(a.get('dead') or (isinstance(a.get('health'), (int, float)) and a['health'] <= 0))
            a['unconscious'] = bool(a.get('unconscious') or 'subdued' in (a.get('state') or ''))
            current[ident] = a
        self.previous = current; self.previous_time = now
        frame['read_ms'] = (time.monotonic() - start) * 1000
        frame['received_at'] = now
        return {'frame': frame, 'geometry': self.geometry if changed else None, 'map_key': key}
