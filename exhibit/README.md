# exhibit

ExHIBIT エンジン (retouch.info) のゲームを動かすための C の部分。画面と音は `ios/App/Exhibit*.swift`。

| ファイル | 役目 |
| --- | --- |
| `exh_data` | シナリオ (`.rld`)、音声書庫 (`res2000.grp`) の目次、画像と音楽の鍵の表 |
| `exh_vm` | シナリオの進行。分岐・呼び出し・変数を処理し、それ以外の命令を 1 つずつ呼び出し側に渡す |
| `exh_image` | 画像 (`.gyu`) と動く絵 (`.dlt`) の展開 |
| `exh_ogg` | Ogg Vorbis を WAV にする (libvorbisfile を使う) |

ファイルの読み込みは全部呼び出し側が行う。`exh_vm_step` が `EXH_NEED_FILE` を返したら、`exh_vm_wanted` のファイルを
`exh_vm_feed` に渡す。ゲームの鍵はゲームのデータと一緒に配る `alicehub-exhibit.json` にあり、ここには置かない。

## 確かめ方

`tests/check.c` は実際のゲームのフォルダーに対して、全部のファイルの展開と、無作為な選択での通しプレイを行う。
内容は表示せず、件数だけを出す。

    cc -O2 -o check tests/check.c exh_vm.c exh_data.c exh_image.c
    ./check <ゲーム> <シナリオの鍵> <def.rld の鍵> <ファイル一覧> story 300
    ./check <ゲーム> <シナリオの鍵> <def.rld の鍵> <ファイル一覧> save 20
    ./check <ゲーム> <シナリオの鍵> <def.rld の鍵> <ファイル一覧> .gyu
    ./check <ゲーム> <シナリオの鍵> <def.rld の鍵> <ファイル一覧> .dlt
