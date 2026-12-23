"""RPGツクールMV のゲームの www を、AliceHub に配る形に並べる。

元のフォルダは読むだけ。配るフォルダには同じドライブのハードリンクを置くので、容量は増えない。

    python package_mv.py <www> <配るフォルダ> <題名> <alicehub-mv.js> [変換した mp4 のフォルダ]

mp4 は webm2mp4.swift で作る。movies/ の webm と同じ名前の物だけを隣に置く。
"""
import json, os, re, shutil, sys
sys.stdout.reconfigure(encoding='utf-8')
MARKER, ENTRY, NAMES, SHIM = 'alicehub-web.json', 'index-alicehub.html', 'alicehub-files.json', 'alicehub-mv.js'
OWN = {MARKER, ENTRY, NAMES, SHIM}
MAIN = '<script type="text/javascript" src="js/main.js"></script>'
# PC のセーブは配らない
SKIP_TOP = {'save'}


def write(path, text):
    # ハードリンクではなく自分のファイルだけを書く
    with open(path, 'w', encoding='utf-8', newline='\n') as f: f.write(text)


def main(src, dst, title, shim, videos=None):
    src, dst = os.path.abspath(src), os.path.abspath(dst)
    if os.path.commonpath([src, dst]) == src or os.path.splitdrive(src)[0].lower() != os.path.splitdrive(dst)[0].lower():
        sys.exit('配るフォルダは、同じドライブの、元のフォルダの外にしてください')
    html = open(os.path.join(src, 'index.html'), encoding='utf-8-sig').read()
    if html.count(MAIN) != 1: sys.exit('index.html に main.js の行が 1 つありません')
    slots = max(100, *[int(n) for n in re.findall(r'maxSavefiles\s*=\s*function\s*\(\)\s*{\s*return\s+(\d+)', open(os.path.join(src, 'js/rpg_managers.js'), encoding='utf-8-sig').read())])
    files, linked, same = [], 0, 0
    for d, dirs, names in os.walk(src):
        if d == src: dirs[:] = [x for x in dirs if x.lower() not in SKIP_TOP]
        for n in names:
            a = os.path.join(d, n); rel = os.path.relpath(a, src).replace(os.sep, '/')
            if n.startswith('.') or n.lower() in ('thumbs.db', 'desktop.ini'): continue
            if rel in OWN: sys.exit('名前が重なっています: ' + rel)
            b = os.path.join(dst, rel); os.makedirs(os.path.dirname(b), exist_ok=True); files.append(rel)
            if os.path.exists(b):
                if os.path.samefile(a, b): same += 1; continue
                sys.exit('中身の違うファイルがもうあります: ' + b)
            os.link(a, b); linked += 1
    if videos:
        for rel in [f for f in files if f.lower().endswith('.webm')]:
            made, to = os.path.join(videos, os.path.basename(rel)[:-5] + '.mp4'), rel[:-5] + '.mp4'
            if to in files or not os.path.isfile(made): sys.exit('mp4 を置けません: ' + to)
            target = os.path.join(dst, to)
            if not os.path.exists(target) or not os.path.samefile(made, target): shutil.copyfile(made, target)
            files.append(to)
    write(os.path.join(dst, SHIM), open(shim, encoding='utf-8').read())
    write(os.path.join(dst, ENTRY), html.replace(MAIN, f'<script type="text/javascript" src="{SHIM}"></script>').lstrip())
    write(os.path.join(dst, NAMES), json.dumps(sorted(files), ensure_ascii=False))
    saves = ['config.rpgsave', 'global.rpgsave', 'common.rpgsave', 'alicehub-gallery.json'] + [f'file{i}.rpgsave' for i in range(1, slots + 1)]
    write(os.path.join(dst, MARKER), json.dumps({'title': title, 'entry': ENTRY, 'saveFiles': saves, 'query': {'slots': str(slots)}}, ensure_ascii=False, indent=1))
    print('linked', linked, 'already there', same, 'slots', slots)


if __name__ == '__main__':
    main(*sys.argv[1:6])
