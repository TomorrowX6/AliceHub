"""Flash のゲーム (exe + SWF + MP3) を、AliceHub に配る形に並べる。

元のフォルダは読むだけ。SWF と MP3 は同じドライブのハードリンクにするので、容量は増えない。
exe の末尾に入っている最初の SWF だけは取り出して boot.swf として書く。

    python package_flash.py <exe> <配るフォルダ> <題名> <押せなくするコマ (無ければ -)> <セーブ名>...
"""
import json, os, struct, sys, zlib
sys.stdout.reconfigure(encoding='utf-8')
MARKER, ENTRY, BOOT = 'alicehub-web.json', 'index.html', 'boot.swf'
PAGE = '''<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<body style="background:#000;color:#fff;font:20px sans-serif;display:grid;place-items:center;height:100vh;margin:0">
<p>このゲームを遊ぶには、Flash に対応した新しい AliceHub が必要です。</p></body></html>
'''


def boot_swf(exe):
    b = open(exe, 'rb').read(); mark, size = struct.unpack('<II', b[-8:])
    if mark != 0xFA123456 or size > len(b) - 8: sys.exit('exe の末尾に SWF がありません')
    s = b[-8 - size:-8]
    if s[:3] not in (b'FWS', b'CWS'): sys.exit('SWF の形ではありません')
    if s[:3] == b'CWS' and len(zlib.decompress(s[8:])) + 8 != struct.unpack('<I', s[4:8])[0]: sys.exit('SWF が壊れています')
    return s


def write(path, data):
    # 自分が前に書いたものか、まだ無いファイルだけ。ハードリンクには書かない
    if os.path.exists(path) and os.stat(path).st_nlink > 1: sys.exit('元のファイルにつながっています: ' + path)
    with open(path, 'wb') as f: f.write(data)


def main(exe, dst, title, hold, *saves):
    exe, dst = os.path.abspath(exe), os.path.abspath(dst); src = os.path.dirname(exe)
    if os.path.splitdrive(src)[0].lower() != os.path.splitdrive(dst)[0].lower() or os.path.commonpath([src, dst]) == src:
        sys.exit('配るフォルダは、同じドライブの、元のフォルダの外にしてください')
    boot = boot_swf(exe); linked = same = 0
    for d, dirs, names in os.walk(src):
        dirs[:] = [x for x in dirs if not x.lower().endswith('.app')]
        for n in names:
            if os.path.splitext(n)[1].lower() not in ('.swf', '.mp3'): continue
            a = os.path.join(d, n); rel = os.path.relpath(a, src)
            if rel == BOOT: sys.exit('名前が重なっています: ' + rel)
            b = os.path.join(dst, rel); os.makedirs(os.path.dirname(b), exist_ok=True)
            if os.path.exists(b):
                if os.path.samefile(a, b): same += 1; continue
                sys.exit('中身の違うファイルがもうあります: ' + b)
            os.link(a, b); linked += 1
    write(os.path.join(dst, BOOT), boot); write(os.path.join(dst, ENTRY), PAGE.encode())
    flash = {'swf': BOOT, 'hold': [] if hold == '-' else [int(x) for x in hold.split(',')]}
    if os.path.isfile(os.path.join(dst, 'gallery', 'events.json')): flash['gallery'] = 'gallery/events.json'
    marker = {'title': title, 'entry': ENTRY, 'saveFiles': [s + '.sol' for s in saves], 'flash': flash}
    write(os.path.join(dst, MARKER), json.dumps(marker, ensure_ascii=False, indent=1).encode())
    print(title, 'linked', linked, 'already there', same, 'boot', len(boot))


if __name__ == '__main__':
    main(*sys.argv[1:])
