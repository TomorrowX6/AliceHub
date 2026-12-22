"""答えの分かっている小さな SWF を作る: make_swf.py <出力 swf> <出力 答え>
答えは 1 行に「x y R G B 許す差 # 説明」。座標は 200x200 のステージ。"""
import struct, sys, zlib

class Bits:
    def __init__(s): s.b = ''
    def u(s, v, n): s.b += format(v & ((1 << n) - 1), '0%db' % n) if n else ''; return s
    def out(s): b = s.b + '0' * (-len(s.b) % 8); return bytes(int(b[i:i + 8], 2) for i in range(0, len(b), 8))
def need(*v): return max(max((x if x >= 0 else ~x).bit_length() for x in v) + 1, 2)
def rect(x0, x1, y0, y1): n = need(x0, x1, y0, y1); b = Bits().u(n, 5); [b.u(v, n) for v in (x0, x1, y0, y1)]; return b.out()
def matrix(sx=1.0, sy=1.0, r0=0.0, r1=0.0, tx=0, ty=0):
    b = Bits(); f = lambda v: int(round(v * 65536)); a = (f(sx), f(sy)); n = need(*a); b.u(1, 1).u(n, 5).u(a[0], n).u(a[1], n)
    if r0 or r1: a = (f(r0), f(r1)); n = need(*a); b.u(1, 1).u(n, 5).u(a[0], n).u(a[1], n)
    else: b.u(0, 1)
    n = need(tx, ty); return b.u(n, 5).u(tx, n).u(ty, n).out()
def cxform(mul=(256,) * 4, add=(0,) * 4): n = need(*mul, *add); b = Bits().u(1, 1).u(1, 1).u(n, 4); [b.u(v, n) for v in mul + add]; return b.out()
def tag(t, d): return (struct.pack('<H', t << 6 | len(d)) if len(d) < 63 else struct.pack('<HI', t << 6 | 63, len(d))) + d
def shape(i, box, fill, loops, tag_id=32):
    """fill: 塗りの 1 件分のバイト列。loops: 点 (ピクセル) の輪の並び"""
    b = Bits().u(1, 4).u(0, 4)
    for k, loop in enumerate(loops):
        x, y = loop[0][0] * 20, loop[0][1] * 20; n = need(x, y); b.u(0, 1).u(7 if not k else 1, 5).u(n, 5).u(x, n).u(y, n)
        if not k: b.u(0, 1).u(1, 1)       # fill0=0, fill1=1
        for px, py in loop[1:] + loop[:1]:
            dx, dy = px * 20 - x, py * 20 - y; n = need(dx, dy); b.u(3, 2).u(n - 2, 4).u(1, 1).u(dx, n).u(dy, n); x += dx; y += dy
    b.u(0, 6)
    return tag(tag_id, struct.pack('<H', i) + rect(*[v * 20 for v in box]) + b'\1' + fill + b'\0' + b.out())
def solid(r, g, b, a=255): return bytes((0, r, g, b, a))
def square(x0, y0, x1, y1): return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
def place(depth, i, m=None, cx=None, clip=None, filters=None, blend=None, name=None):
    f = 2 | (4 if m is not None else 0) | (8 if cx else 0) | (32 if name else 0) | (64 if clip else 0); g = (1 if filters else 0) | (2 if blend else 0)
    d = bytes((f, g)) + struct.pack('<HH', depth, i) + (m or b'') + (cx or b'') + (name.encode() + b'\0' if name else b'') + (struct.pack('<H', clip) if clip else b'') + (filters or b'') + (bytes((blend,)) if blend else b'')
    return tag(70, d)
def fixed(v): return struct.pack('<i', int(round(v * 65536)))
def sprite(i, body): return tag(39, struct.pack('<HH', i, 1) + body + tag(1, b'') + tag(0, b''))

out, ans = [], []
def expect(x, y, rgb, tol, why): ans.append('%g %g %d %d %d %d # %s' % (x, y, *rgb, tol, why))
W = (255, 255, 255)
# 1: 赤い四角に穴 (偶奇)
out.append(shape(1, (0, 40, 0, 40), solid(255, 0, 0), [square(0, 0, 40, 40), square(10, 10, 30, 30)])); out.append(place(1, 1, matrix(tx=0, ty=0)))
expect(5, 5, (255, 0, 0), 0, 'ring'); expect(20, 20, W, 0, 'hole'); expect(45, 5, W, 0, 'outside')
# 2: 横の線形グラデーション 黒→青 (x 50..90)
grad = b'\x10' + matrix(sx=40 * 20 / 32768, sy=40 * 20 / 32768, tx=70 * 20, ty=20 * 20) + b'\2' + bytes((0, 0, 0, 0, 255, 255, 0, 0, 255, 255))
out.append(shape(2, (50, 90, 0, 40), grad, [square(50, 0, 90, 40)])); out.append(place(2, 2, matrix()))
expect(50.5, 20, (0, 0, 3), 3, 'gradient start'); expect(70, 20, (0, 0, 128), 4, 'gradient middle'); expect(89.5, 20, (0, 0, 252), 3, 'gradient end')
# 3: 画像 2x2 (透明度つき、掛けてある値) を 20 倍で
px = bytes((255, 255, 0, 0, 255, 0, 255, 0, 128, 0, 0, 128, 0, 0, 0, 0))
out.append(tag(36, struct.pack('<HBHH', 3, 5, 2, 2) + zlib.compress(px)))
out.append(shape(4, (100, 140, 0, 40), b'\x43' + struct.pack('<H', 3) + matrix(sx=400, sy=400, tx=100 * 20, ty=0), [square(100, 0, 140, 40)])); out.append(place(3, 4, matrix()))
expect(110, 10, (255, 0, 0), 0, 'bitmap 0,0'); expect(130, 10, (0, 255, 0), 0, 'bitmap 1,0'); expect(110, 30, (127, 127, 255), 1, 'bitmap half alpha'); expect(130, 30, W, 0, 'bitmap clear')
# 5: 色の変換 (緑を 50% の透明度に、青を足す)
out.append(shape(5, (0, 40, 0, 40), solid(0, 255, 0), [square(0, 0, 40, 40)])); out.append(place(4, 5, matrix(tx=150 * 20), cxform((256, 256, 256, 128), (0, 0, 255, 0))))
expect(170, 20, (127, 255, 255), 2, 'color transform')
# 6: マスク (三角ではなく小さい四角) の中だけ見える。下の段に入れ子
out.append(shape(6, (0, 20, 0, 20), solid(9, 9, 9, 10), [square(0, 0, 20, 20)]))
out.append(place(10, 6, matrix(tx=10 * 20, ty=60 * 20), clip=13)); out.append(place(11, 6, matrix(tx=20 * 20, ty=60 * 20), clip=12)); out.append(place(12, 5, matrix(tx=0, ty=50 * 20))); out.append(place(13, 1, matrix(tx=0, ty=50 * 20)))
expect(25, 70, (0, 255, 0), 0, 'nested mask inside'); expect(15, 62, W, 0, 'inner mask off, ring hole'); expect(35, 70, W, 0, 'outside outer mask'); expect(12, 78, W, 0, 'hole'); expect(29, 79, (0, 255, 0), 0, 'nested corner')
expect(5, 55, W, 0, 'ring hidden by mask')
# 7: 乗算
out.append(shape(7, (0, 40, 0, 40), solid(255, 255, 0), [square(0, 0, 40, 40)])); out.append(place(20, 7, matrix(tx=50 * 20, ty=50 * 20))); out.append(shape(8, (0, 40, 0, 40), solid(0, 255, 255), [square(0, 0, 40, 40)])); out.append(place(21, 8, matrix(tx=70 * 20, ty=50 * 20), blend=3))
expect(60, 70, (255, 255, 0), 0, 'yellow'); expect(80, 70, (0, 255, 0), 1, 'multiply'); expect(100, 70, (0, 255, 255), 1, 'multiply on white')
# 8: まとめて半透明 (重なった 2 枚が 1 枚として薄くなる)
out.append(sprite(9, place(1, 7, matrix()) + place(2, 8, matrix(tx=20 * 20)))); out.append(place(22, 9, matrix(tx=120 * 20, ty=50 * 20), cxform((256, 256, 256, 128)), blend=2))
expect(130, 70, (255, 255, 127), 2, 'layer left'); expect(150, 70, (127, 255, 255), 2, 'layer overlap')
# 9: 影 (下へ 10 ピクセル、ぼかし 0、黒)
shadow = b'\1\0' + bytes((0, 0, 0, 255)) + fixed(0) + fixed(0) + fixed(3.14159265 / 2) + fixed(10) + struct.pack('<H', 256) + b'\x21'
out.append(place(30, 8, matrix(sx=.5, sy=.5, tx=10 * 20, ty=110 * 20), filters=shadow))
expect(20, 120, (0, 255, 255), 1, 'shadow source'); expect(20, 135, (0, 0, 0), 1, 'shadow'); expect(20, 145, W, 1, 'below shadow'); expect(35, 125, W, 1, 'beside shadow')
# 10: 光彩 (ぼかし 8、強さ 2) は外側だけ、外へ行くほど薄い
glow = b'\1\2' + bytes((255, 0, 0, 255)) + fixed(8) + fixed(8) + struct.pack('<H', 512) + b'\x21'
out.append(place(31, 8, matrix(sx=.5, sy=.5, tx=60 * 20, ty=110 * 20), filters=glow))
expect(70, 120, (0, 255, 255), 1, 'glow source'); expect(81, 120, (255, 64, 64), 40, 'glow near'); expect(86, 120, W, 4, 'glow far')
# 11: 色の行列 (赤と青を入れ替える)
mat = b'\1\6' + b''.join(struct.pack('<f', v) for v in (0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0))
out.append(place(32, 7, matrix(sx=.5, sy=.5, tx=110 * 20, ty=110 * 20), filters=mat)); expect(120, 120, (0, 255, 255), 1, 'color matrix')
# 12: 45 度に回した四角
out.append(place(33, 7, matrix(sx=.5, sy=.5, r0=.5, r1=-.5, tx=170 * 20, ty=105 * 20))); expect(170, 125, (255, 255, 0), 0, 'rotated'); expect(153, 108, W, 0, 'rotated corner')
# 13: 線 (太さ 6)
b = Bits().u(0, 4).u(1, 4); b.u(0, 1).u(9, 5).u(need(200, 3400), 5).u(200, need(200, 3400)).u(3400, need(200, 3400)).u(1, 1); n = need(1600, 0); b.u(3, 2).u(n - 2, 4).u(1, 1).u(1600, n).u(0, n).u(0, 6)
out.append(tag(32, struct.pack('<H', 13) + rect(100, 1900, 3300, 3500) + b'\0' + b'\1' + struct.pack('<H', 120) + bytes((0, 0, 255, 255)) + b.out())); out.append(place(40, 13, matrix()))
expect(50, 170, (0, 0, 255), 0, 'line'); expect(50, 172, (0, 0, 255), 0, 'line edge'); expect(50, 174.5, W, 0, 'below line'); expect(50, 165.5, W, 0, 'above line')
# 14: 半透明の塗りが重ならないこと (同じ図形の輪が隣り合う)
out.append(shape(14, (0, 40, 0, 20), solid(0, 0, 0, 128), [square(0, 0, 20, 20), square(20, 0, 40, 20)])); out.append(place(41, 14, matrix(tx=110 * 20, ty=160 * 20)))
expect(120, 170, (127, 127, 127), 1, 'half'); expect(130, 170, (127, 127, 127), 1, 'no seam')
body = rect(0, 4000, 0, 4000) + b'\0\x18' + struct.pack('<H', 1) + tag(9, b'\xff\xff\xff') + b''.join(out) + tag(1, b'') + tag(0, b'')
open(sys.argv[1], 'wb').write(b'FWS\x08' + struct.pack('<I', 8 + len(body)) + body); open(sys.argv[2], 'w').write('\n'.join(ans) + '\n')
