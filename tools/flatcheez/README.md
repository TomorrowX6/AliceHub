# ふらっちーず配布パッケージ

元のゲームデータは読み取り専用として扱い、出力先は元フォルダの外に置く。SWF と音声はハードリンク、ギャラリー画像と設定は新しいファイルにする。ゲーム素材はこのリポジトリに含めない。

## 1・2 (Flash)

1. `python3 gallery_catalog.py <SWFのフォルダ> <出力先>/gallery` でイベント一覧を作る。
2. `gallery_render.swift` を `main.swift` としてコンパイルし、`<SWFのフォルダ> <出力先>/gallery/events.json <出力先>` を渡す。コンパイルには `flash/tests/bridge.h`、`flash/fl_swf.c`、`flash/fl_player.c`、`flash/fl_mix.c`、`ios/App/FlashRenderer.swift`、Metal、zlib が必要。暗転だけの項目は生成時に一覧から外す。
3. `python3 package_flash.py <exe> <出力先> <題名> <入力を止めるコマまたは-> <セーブ名>...` を実行する。`gallery/events.json` があればマーカーに登録する。

ギャラリーは初期状態で全項目を表示する。ゲーム中に記録したシーンと追加セーブ40枠はiOSアプリ側が管理する。

## 3 (RPGツクールMV)

`python3 package_mv.py <www> <出力先> <題名> runtime/alicehub-mv.js [変換済みmp4のフォルダ]` を実行する。セーブを100枠以上にし、ギャラリー保存用ファイルを許可する。`node tests/mv_gallery.mjs` でランタイムの動作を確認できる。
