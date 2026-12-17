import { common } from '@kit.AbilityKit';
import { preferences } from '@kit.ArkData';
import {
  accentCardWashStart,
  accentOnSurface,
  contrastOnColor,
  createDefaultLightPalette,
  formatBytes,
  ThemePalette,
  tonalButtonBg,
  withAlphaHex
} from '../model/Theme';
import { FontFileEntry } from '../model/Types';
import {
  CardDivider,
  SectionHeader,
  StatusChip,
  TonalIconBox
} from './AndroidUiKit';

const UI_EXTRAS_PREFS: string = 'alicehub_ui_extras';
const SCROLLBAR_SCALE_PREFIX: string = 'scrollbar_scale_v1_';

function loadScrollbarScale(gameKey: string): number {
  const ctx: common.UIAbilityContext | undefined =
    AppStorage.get<common.UIAbilityContext>('alicehub_context');
  if (ctx === undefined) {
    return 100;
  }
  try {
    const store: preferences.Preferences = preferences.getPreferencesSync(ctx, { name: UI_EXTRAS_PREFS });
    const key: string = SCROLLBAR_SCALE_PREFIX + gameKey.trim().toLowerCase();
    const raw: preferences.ValueType = store.getSync(key, 100);
    const num: number = typeof raw === 'number' ? raw : 100;
    return Math.max(50, Math.min(200, Math.round(num)));
  } catch (_err) {
    return 100;
  }
}

function saveScrollbarScale(gameKey: string, scale: number): void {
  const ctx: common.UIAbilityContext | undefined =
    AppStorage.get<common.UIAbilityContext>('alicehub_context');
  if (ctx === undefined) {
    return;
  }
  const clamped: number = Math.max(50, Math.min(200, Math.round(scale)));
  try {
    const store: preferences.Preferences = preferences.getPreferencesSync(ctx, { name: UI_EXTRAS_PREFS });
    const key: string = SCROLLBAR_SCALE_PREFIX + gameKey.trim().toLowerCase();
    store.putSync(key, clamped);
    store.flush().catch((_e: Error) => {
      // Ignore flush error
    });
  } catch (_err) {
    // Ignore
  }
}

@Component
export struct FontSettingsSheet {
  @Prop gameKey: string = '';
  @Prop gameTitle: string = '';
  @Prop accentHex: string = '#3F51B5';
  @Prop fontPath: string = '';
  @Prop fontName: string = '';
  @Prop @Watch('onExternalFontScaleChange') fontScale: number = 100;
  @Prop customFonts: FontFileEntry[] = [];
  @Prop palette: ThemePalette = createDefaultLightPalette();

  onClose: () => void = () => {};
  onSelectFont: (path: string, name: string) => void = (_path: string, _name: string) => {};
  onImportFont: () => void = () => {};
  onUpdateFontScale: (scale: number) => void = (_scale: number) => {};

  @State private localFontScale: number = 100;
  @State private scrollbarScale: number = 100;

  aboutToAppear(): void {
    this.localFontScale = Math.max(60, Math.min(180, Math.round(this.fontScale)));
    this.scrollbarScale = loadScrollbarScale(this.gameKey);
  }

  private onExternalFontScaleChange(): void {
    this.localFontScale = Math.max(60, Math.min(180, Math.round(this.fontScale)));
  }

  private resolvedAccent(): string {
    return this.accentHex.length > 0 ? this.accentHex : this.palette.accent;
  }

  private tunedAccent(): string {
    return accentOnSurface(this.resolvedAccent(), this.palette);
  }

  private activeFontLabel(): string {
    if (this.fontPath.length === 0) {
      return '默认内置字体';
    }
    return this.fontName.length > 0 ? this.fontName : '自定义字体';
  }

  private previewFontSize(): number {
    const scaled: number = Math.round(14.0 * (this.localFontScale / 100.0));
    return Math.max(9, Math.min(26, scaled));
  }

  private previewLineHeight(): number {
    return Math.round(this.previewFontSize() * 1.45);
  }

  private previewScrollbarWidth(): number {
    return Math.max(3, Math.min(16, Math.round(6.0 * (this.scrollbarScale / 100.0))));
  }

  private handleResetDefaults(): void {
    this.localFontScale = 100;
    this.scrollbarScale = 100;
    saveScrollbarScale(this.gameKey, 100);
    this.onSelectFont('', '');
    this.onUpdateFontScale(100);
  }

  build() {
    Column() {
      // Flat Android Top App Bar
      Row({ space: 6 }) {
        Stack({ alignContent: Alignment.Center }) {
          Image($r('app.media.ic_arrow_back'))
            .width(22)
            .height(22)
            .objectFit(ImageFit.Contain)
            .fillColor(this.palette.textPrimary)
        }
        .width(40)
        .height(40)
        .borderRadius(20)
        .onClick(() => {
          this.onClose();
        })

        Text('字体设置')
          .fontSize(20)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.palette.textPrimary)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1)
      }
      .width('100%')
      .height(56)
      .padding({ left: 8, right: 16 })
      .backgroundColor(this.palette.background)
      .alignItems(VerticalAlign.Center)

      Scroll() {
        Column({ space: 12 }) {
          // Hero Card
          Column({ space: 14 }) {
            Row({ space: 12 }) {
              TonalIconBox({
                iconRes: $r('app.media.ic_font'),
                accentHex: this.resolvedAccent(),
                palette: this.palette,
                boxSize: 44,
                glyphSize: 22,
                boxRadius: 14
              })

              Column({ space: 5 }) {
                Text(this.gameTitle.length > 0 ? this.gameTitle : '游戏字体与缩放')
                  .fontSize(17)
                  .fontWeight(FontWeight.Bold)
                  .fontColor(this.palette.textPrimary)
                  .maxLines(1)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })

                Row({ space: 6 }) {
                  StatusChip({
                    label: this.activeFontLabel(),
                    customAccentHex: this.fontPath.length > 0 ? this.resolvedAccent() : '',
                    tone: 'neutral',
                    palette: this.palette,
                    chipFontSize: 11.5
                  })
                  StatusChip({
                    label: '字号 ' + this.localFontScale.toString() + '%',
                    customAccentHex: this.resolvedAccent(),
                    palette: this.palette,
                    chipFontSize: 11.5
                  })
                }
              }
              .layoutWeight(1)
              .alignItems(HorizontalAlign.Start)
            }
            .width('100%')
            .alignItems(VerticalAlign.Center)

            Row({ space: 10 }) {
              Button() {
                Row({ space: 6 }) {
                  Image($r('app.media.ic_add'))
                    .width(17)
                    .height(17)
                    .objectFit(ImageFit.Contain)
                    .fillColor(contrastOnColor(this.tunedAccent()))
                  Text('导入自定义字体')
                    .fontSize(13.5)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(contrastOnColor(this.tunedAccent()))
                }
                .alignItems(VerticalAlign.Center)
                .justifyContent(FlexAlign.Center)
              }
              .layoutWeight(1)
              .height(44)
              .backgroundColor(this.tunedAccent())
              .borderRadius(14)
              .onClick(() => {
                this.onImportFont();
              })

              Button('恢复默认')
                .height(44)
                .padding({ left: 16, right: 16 })
                .fontSize(13.5)
                .fontWeight(FontWeight.Medium)
                .fontColor(this.tunedAccent())
                .backgroundColor(tonalButtonBg(this.resolvedAccent(), this.palette))
                .borderRadius(14)
                .onClick(() => {
                  this.handleResetDefaults();
                })
            }
            .width('100%')

            Text('支持导入 .ttf / .otf / .ttc 字体文件，导入后可在所有游戏间复用。')
              .fontSize(12)
              .lineHeight(17)
              .fontColor(this.palette.textMuted)
              .width('100%')
          }
          .width('100%')
          .padding(16)
          .borderRadius(20)
          .backgroundColor(this.palette.surface)
          .linearGradient({
            direction: GradientDirection.Right,
            colors: [
              [accentCardWashStart(this.resolvedAccent(), this.palette.isDark), 0.0],
              [withAlphaHex(this.resolvedAccent(), 0), 0.58],
              [withAlphaHex(this.resolvedAccent(), 0), 1.0]
            ]
          })
          .border({ width: 1, color: this.palette.cardBorder })

          // Font Library List Card
          SectionHeader({
            headerTitle: '字体库 (' + (this.customFonts.length + 1).toString() + ')',
            accentHex: this.resolvedAccent(),
            topSpacing: 4,
            palette: this.palette
          })

          Column() {
            // Built-in default font row
            Row({ space: 12 }) {
              Stack({ alignContent: Alignment.Center }) {
                if (this.fontPath.length === 0) {
                  Column()
                    .width(10)
                    .height(10)
                    .borderRadius(5)
                    .backgroundColor(this.tunedAccent())
                }
              }
              .width(20)
              .height(20)
              .borderRadius(10)
              .border({
                width: 2,
                color: this.fontPath.length === 0 ? this.tunedAccent() : this.palette.textMuted
              })
              .flexShrink(0)

              Column({ space: 2 }) {
                Text('默认内置字体 (HarmonyOS Sans)')
                  .fontSize(15)
                  .fontWeight(this.fontPath.length === 0 ? FontWeight.Bold : FontWeight.Medium)
                  .fontColor(this.fontPath.length === 0 ? this.tunedAccent() : this.palette.textPrimary)
                Text('完整支持中日英字符集，开箱即用')
                  .fontSize(12)
                  .fontColor(this.palette.textMuted)
              }
              .layoutWeight(1)
              .alignItems(HorizontalAlign.Start)

              if (this.fontPath.length === 0) {
                Image($r('app.media.ic_check'))
                  .width(20)
                  .height(20)
                  .objectFit(ImageFit.Contain)
                  .fillColor(this.tunedAccent())
              }
            }
            .width('100%')
            .constraintSize({ minHeight: 58 })
            .padding({ left: 16, right: 16, top: 12, bottom: 12 })
            .alignItems(VerticalAlign.Center)
            .onClick(() => {
              this.onSelectFont('', '');
            })

            // Imported custom fonts
            ForEach(this.customFonts, (font: FontFileEntry) => {
              Column() {
                CardDivider({ palette: this.palette, insetHorizontal: 16 })
                Row({ space: 12 }) {
                  Stack({ alignContent: Alignment.Center }) {
                    if (this.fontPath === font.path) {
                      Column()
                        .width(10)
                        .height(10)
                        .borderRadius(5)
                        .backgroundColor(this.tunedAccent())
                    }
                  }
                  .width(20)
                  .height(20)
                  .borderRadius(10)
                  .border({
                    width: 2,
                    color: this.fontPath === font.path ? this.tunedAccent() : this.palette.textMuted
                  })
                  .flexShrink(0)

                  Column({ space: 2 }) {
                    Text(font.name)
                      .fontSize(15)
                      .fontWeight(this.fontPath === font.path ? FontWeight.Bold : FontWeight.Medium)
                      .fontColor(this.fontPath === font.path ? this.tunedAccent() : this.palette.textPrimary)
                      .maxLines(1)
                      .textOverflow({ overflow: TextOverflow.Ellipsis })
                    Text('自定义字体 · ' + formatBytes(font.sizeBytes))
                      .fontSize(12)
                      .fontColor(this.palette.textMuted)
                  }
                  .layoutWeight(1)
                  .alignItems(HorizontalAlign.Start)

                  if (this.fontPath === font.path) {
                    Image($r('app.media.ic_check'))
                      .width(20)
                      .height(20)
                      .objectFit(ImageFit.Contain)
                      .fillColor(this.tunedAccent())
                  }
                }
                .width('100%')
                .constraintSize({ minHeight: 58 })
                .padding({ left: 16, right: 16, top: 12, bottom: 12 })
                .alignItems(VerticalAlign.Center)
                .onClick(() => {
                  this.onSelectFont(font.path, font.name);
                })
              }
              .width('100%')
            }, (font: FontFileEntry) => font.path)
          }
          .width('100%')
          .borderRadius(20)
          .backgroundColor(this.palette.surface)
          .border({ width: 1, color: this.palette.cardBorder })
          .clip(true)

          // Font Scale & Scrollbar Scale Card with Live Preview
          SectionHeader({
            headerTitle: '字号缩放与滚动条比例',
            accentHex: this.resolvedAccent(),
            topSpacing: 6,
            palette: this.palette
          })

          Column() {
            // Live Preview Box
            Column({ space: 8 }) {
              Text('实时排版预览')
                .fontSize(12)
                .fontWeight(FontWeight.Medium)
                .fontColor(this.palette.textMuted)
                .width('100%')

              Row({ space: 10 }) {
                Column({ space: 4 }) {
                  Text('「ガハハハ！俺様こそが鬼畜戦士ランス様だ！」')
                    .fontSize(this.previewFontSize())
                    .lineHeight(this.previewLineHeight())
                    .fontColor(this.palette.textPrimary)
                    .width('100%')
                  Text('「嘎哈哈哈！本大爷就是鬼畜战士兰斯大人！」')
                    .fontSize(this.previewFontSize())
                    .lineHeight(this.previewLineHeight())
                    .fontColor(this.palette.textSecondary)
                    .width('100%')
                }
                .layoutWeight(1)
                .alignItems(HorizontalAlign.Start)

                // Mini scrollbar preview track
                Column() {
                  Column()
                    .width(this.previewScrollbarWidth())
                    .height(28)
                    .borderRadius(this.previewScrollbarWidth() / 2)
                    .backgroundColor(this.tunedAccent())
                }
                .width(Math.max(10, this.previewScrollbarWidth() + 4))
                .height(64)
                .padding({ top: 6, bottom: 6 })
                .borderRadius(8)
                .backgroundColor(this.palette.surface)
                .alignItems(HorizontalAlign.Center)
                .justifyContent(FlexAlign.Start)
              }
              .width('100%')
              .padding(14)
              .borderRadius(14)
              .backgroundColor(this.palette.surfaceVariant)
              .border({ width: 1, color: this.palette.divider })
              .alignItems(VerticalAlign.Center)
            }
            .width('100%')
            .padding(16)

            CardDivider({ palette: this.palette, insetHorizontal: 16 })

            // Font Scale Slider (60%~180%)
            Column({ space: 6 }) {
              Row() {
                Text('字体缩放比例')
                  .fontSize(14.5)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(this.palette.textPrimary)
                  .layoutWeight(1)
                Text(this.localFontScale.toString() + '%')
                  .fontSize(14)
                  .fontWeight(FontWeight.Bold)
                  .fontFamily('monospace')
                  .fontColor(this.tunedAccent())
              }
              .width('100%')

              Slider({
                value: this.localFontScale,
                min: 60,
                max: 180,
                step: 5,
                style: SliderStyle.OutSet
              })
                .selectedColor(this.tunedAccent())
                .trackColor(this.palette.surfaceVariant)
                .blockColor('#FFFFFF')
                .onChange((val: number, _mode: SliderChangeMode) => {
                  const rounded: number = Math.round(val);
                  this.localFontScale = rounded;
                  this.onUpdateFontScale(rounded);
                })

              Text('调整游戏对话框文字渲染大小 (60% ~ 180%)，默认 100%。')
                .fontSize(11.5)
                .fontColor(this.palette.textMuted)
                .width('100%')
            }
            .width('100%')
            .padding(16)

            CardDivider({ palette: this.palette, insetHorizontal: 16 })

            // Scrollbar Scale Slider (50%~200%)
            Column({ space: 6 }) {
              Row() {
                Text('滚动条缩放比例')
                  .fontSize(14.5)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(this.palette.textPrimary)
                  .layoutWeight(1)
                Text(this.scrollbarScale.toString() + '%')
                  .fontSize(14)
                  .fontWeight(FontWeight.Bold)
                  .fontFamily('monospace')
                  .fontColor(this.tunedAccent())
              }
              .width('100%')

              Slider({
                value: this.scrollbarScale,
                min: 50,
                max: 200,
                step: 5,
                style: SliderStyle.OutSet
              })
                .selectedColor(this.tunedAccent())
                .trackColor(this.palette.surfaceVariant)
                .blockColor('#FFFFFF')
                .onChange((val: number, _mode: SliderChangeMode) => {
                  const rounded: number = Math.round(val);
                  this.scrollbarScale = rounded;
                  saveScrollbarScale(this.gameKey, rounded);
                })

              Text('在触屏设备上放大历史对话与列表滚动条以便手指拖动 (50% ~ 200%)。')
                .fontSize(11.5)
                .fontColor(this.palette.textMuted)
                .width('100%')
            }
            .width('100%')
            .padding(16)
          }
          .width('100%')
          .borderRadius(20)
          .backgroundColor(this.palette.surface)
          .border({ width: 1, color: this.palette.cardBorder })
        }
        .padding({ left: 16, right: 16, top: 6, bottom: 28 })
        .width('100%')
      }
      .layoutWeight(1)
      .width('100%')
    }
    .width('100%')
    .height('100%')
    .backgroundColor(this.palette.background)
  }
}
