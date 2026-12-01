"""Geometry, transforms, and read-only recovery tests using our own Lua VM."""
import ctypes as C
import math
import os
import struct
import unittest

from live_data import Connection, GAME_EXE, TILE_STRIDE, discover_game, geometry_from_tiles
from memory_reader import Memory
from viewer import Viewport


class MapMathTests(unittest.TestCase):
    def test_zoom_keeps_cursor_world_position(self):
        v = Viewport(); anchor = v.world(123, 456)
        v.zoom(2.3, 123, 456)
        self.assertAlmostEqual(v.world(123, 456)[0], anchor[0])
        self.assertAlmostEqual(v.world(123, 456)[1], anchor[1])

    def test_fit_and_coordinate_roundtrip(self):
        v = Viewport(); bounds = (512, 1328, 2528, 4752)
        v.fit(bounds)
        for point in [(512, 1328), (2528, 4752), (1700, 3500)]:
            x, y = v.screen(*point)
            self.assertTrue(0 <= x <= v.width and 0 <= y <= v.height)
            wx, wy = v.world(x, y)
            self.assertAlmostEqual(wx, point[0]); self.assertAlmostEqual(wy, point[1])

    def test_padded_grid_wall_and_world_alignment(self):
        raw = bytearray(3 * 4 * TILE_STRIDE)
        for i in range(12): struct.pack_into('<d', raw, i * TILE_STRIDE, 100)
        struct.pack_into('<d', raw, (2 * 3 + 1) * TILE_STRIDE + 8, 7)
        geom = geometry_from_tiles(raw, 2, 3, 16, 16, ('test',))
        self.assertEqual(geom.image.size, (3, 4))
        self.assertEqual((geom.world_width, geom.world_height), (48, 64))
        self.assertEqual(geom.walls, 1)
        self.assertEqual(geom.image.getpixel((1, 2)), (146, 163, 178))
        self.assertNotEqual(geom.image.getpixel((0, 2)), (146, 163, 178))

    def test_invalid_grid_is_rejected(self):
        with self.assertRaises(ValueError):
            geometry_from_tiles(b'bad', 2, 3, 16, 16, ('test',))
        raw = bytearray(4 * TILE_STRIDE)
        struct.pack_into('<d', raw, 0, math.nan)
        with self.assertRaises(ValueError):
            geometry_from_tiles(raw, 1, 1, 16, 16, ('test',))


class IsolatedLuaTests(unittest.TestCase):
    def setUp(self):
        self.dll_dir = os.add_dll_directory(str(GAME_EXE.parent))
        self.lua = C.CDLL(str(GAME_EXE.parent / 'lua51.dll'))
        p = C.c_void_p
        signatures = [
            ('luaL_newstate', [], p), ('luaL_openlibs', [p], None),
            ('luaL_loadbuffer', [p, C.c_char_p, C.c_size_t, C.c_char_p], C.c_int),
            ('lua_pcall', [p, C.c_int, C.c_int, C.c_int], C.c_int),
            ('lua_getfield', [p, C.c_int, C.c_char_p], None),
            ('lua_topointer', [p, C.c_int], p), ('lua_close', [p], None),
        ]
        for name, args, restype in signatures:
            fn = getattr(self.lua, name); fn.argtypes = args; fn.restype = restype
        self.state = self.lua.luaL_newstate(); self.lua.luaL_openlibs(self.state)
        self.execute('''
          local ffi=require('ffi')
          ffi.cdef[[typedef struct {double id, wallID, roofID, neighborWalls,
            burn[4], wet[4], wetTotal; unsigned char burnTotal; bool roofObstructed;
          } audit_floor_structure;]]
          function make_world(name)
            local tiles=ffi.new('audit_floor_structure[?]',12)
            for i=0,11 do tiles[i].id=100 end
            tiles[7].wallID=7
            local proto={ENEMY=true, class='goon', relationshipBitmask=2}
            local a=setmetatable({id='fixture_guard',x=12,y=20,health=75,
              dead=false,alertnessID=1,viewAngle=-90,
              state=setmetatable({}, {__index={id='goon_idle'}})}, {__index=proto})
            return {mapID=name,npcs={a},fighterNPCs={a},gridWidth=2,gridHeight=3,
              tileWidth=16,tileHeight=16,decompressedMapData=string.rep('x',20000),
              floorTileGrid={tiles=tiles,gridWidth=2,gridHeight=3,_gridWidth=3,
                tileWidth=16,tileHeight=16}}
          end
          game={worldObject=make_world('fixture_a'),playerActor={id='player',x=10,y=10},
            EVENTS={},enabledModules={}}
        ''')
        self.lua.lua_getfield(self.state, -10002, b'game')
        self.game = self.lua.lua_topointer(self.state, -1)
        self.conn = Connection()
        self.conn.mem = Memory(os.getpid())
        self.conn.game = self.game
        self.conn.connected_pid = os.getpid()

    def execute(self, text):
        data = text.encode('ascii')
        self.assertEqual(self.lua.luaL_loadbuffer(self.state, data, len(data), b'map_test_fixture'), 0)
        self.assertEqual(self.lua.lua_pcall(self.state, 0, 0, 0), 0)

    def tearDown(self):
        self.conn.close(); self.lua.lua_close(self.state); self.dll_dir.close()

    def test_discovery_real_layout_and_world_switch(self):
        self.assertEqual(discover_game(self.conn.mem), self.game)
        first = self.conn.poll()
        self.assertEqual(first['geometry'].walls, 1)
        self.assertEqual(first['frame']['player']['x'], 10)
        a = first['frame']['actors'][0]
        self.assertTrue(a['enemy']); self.assertEqual(a['class'], 'goon')
        self.assertEqual(a['state'], 'goon_idle')
        self.execute("game.worldObject.npcs[1].x=18; game.worldObject.npcs[1].alertnessID=4; game.worldObject.npcs[1].state={id='goon_combat'}")
        second = self.conn.poll()
        self.assertTrue(second['frame']['actors'][0]['moving'])
        self.assertEqual(second['frame']['actors'][0]['alert_name'], '战斗')
        self.assertIsNone(second['geometry'])
        self.execute("game.worldObject=make_world('fixture_b')")
        third = self.conn.poll()
        self.assertNotEqual(third['map_key'], first['map_key'])
        self.assertIsNotNone(third['geometry'])
        self.assertIsNone(third['frame']['actors'][0]['moving'])
        self.execute('game.worldObject=nil; game.playerActor=nil')
        self.assertIsNone(self.conn.poll())
        self.assertIsNone(self.conn.geometry)


if __name__ == '__main__': unittest.main()
