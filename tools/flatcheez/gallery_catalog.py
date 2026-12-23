"""Build an unlocked, event-level Flash gallery manifest from SWF frame labels.

Usage: gallery_catalog.py <fz1|fz2 SWF directory> <output gallery directory>
The original SWFs are only read. gallery_render.swift renders each listed frame.
"""
import json
import re
import struct
import sys
import zlib
from pathlib import Path

STORY_2 = ['intro', 'main1', 'main2', 'main3', 'main4', 'main5', 'sayaka', 'sekiguchi']
SKIP = re.compile(r'^(?:BGM|SE\d|load|delete|No_Data|debug|デバッグ)|(?:debug|デバッグ|切替|select|_end$|end$|終$|へ$|quit|reset|menu|manual|comp)', re.I)


def labels(path):
    data = path.read_bytes()
    if data[:3] == b'CWS':
        data = b'FWS' + data[3:8] + zlib.decompress(data[8:])
    if data[:3] != b'FWS':
        raise ValueError(f'Not a SWF: {path}')
    bits = data[8] >> 3
    offset = 8 + (5 + 4 * bits + 7) // 8 + 4
    frame = 1
    while offset < len(data):
        header, = struct.unpack_from('<H', data, offset)
        offset += 2
        tag, length = header >> 6, header & 63
        if length == 63:
            length, = struct.unpack_from('<I', data, offset)
            offset += 4
        body = data[offset:offset + length]
        offset += length
        if tag == 1:
            frame += 1
        elif tag == 43:
            yield frame, body.split(b'\0')[0].decode('utf-8', 'replace')
        elif tag == 0:
            break


def catalog(source):
    first = (source / 'flatcheez.swf').exists()
    movies = [source / 'flatcheez.swf'] if first else [source / (name + '.swf') for name in STORY_2]
    if not all(movie.is_file() for movie in movies):
        raise FileNotFoundError('Some story SWFs are missing')
    entries = []
    for movie in movies:
        for frame, label in labels(movie):
            if first and frame < 117:
                continue
            if SKIP.search(label) or label.lower().startswith(('top', 'map説明')):
                continue
            if not first and movie.stem == 'main4' and re.match(r'^[ABCD]_?\d', label, re.I):
                continue
            if not first and movie.stem == 'intro' and label == 'intro_skip':
                continue
            if not first and label.endswith(('手前', '終')):
                continue
            identifier = f'{movie.stem}-{frame:05d}'
            entries.append({'title': label, 'group': movie.stem, 'swf': movie.name, 'frame': frame,
                            'image': f'gallery/{identifier}.jpg'})
    return entries


def main(source, output):
    output.mkdir(parents=True, exist_ok=True)
    entries = catalog(source)
    (output / 'events.json').write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'{source.name}: {len(entries)} events')


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]))
