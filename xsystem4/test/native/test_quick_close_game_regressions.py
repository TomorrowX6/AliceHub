"""Source-level guards for Quick Close Game in the non-Android runtime menus.

Android's FloatingModifierOverlay kills the game process after confirmation. The
other platforms must add the entry below Quick Restart Game and reuse the quit /
stop path they already have instead of inventing a second lifecycle.
"""
from pathlib import Path
import plistlib
import unittest


REPO = Path(__file__).resolve().parents[3]
IOS_APP = REPO / "ios/App"
IOS_PLATFORM = REPO / "ios/EnginePlatform.m"
MACOS = REPO / "macos"
HUB = REPO / "cmake/switch/hub"
WINUI = REPO / "windows/AliceHub.WinUI"
LINUX_DESKTOP = REPO / "linux-desktop"
WEB = REPO / "web"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class QuickCloseGameTests(unittest.TestCase):
    def test_ios_menu_entry_is_below_restart_and_confirms_first(self):
        view = read(IOS_APP / "ModifierView.swift")
        restart = view.index('Label("快速重启游戏"')
        close = view.index('Label("快速关闭游戏"')
        self.assertLess(restart, close)
        self.assertIn('title: localized("快速关闭游戏")', view)
        self.assertIn('message: localized("要关闭当前游戏吗？未保存的进度将会丢失。")', view)
        self.assertIn("ModifierBridge.closeGame(engine: engine)", view)
        bridge = read(IOS_APP / "ModifierBridge.swift")
        self.assertIn('xsystem35_modifier_apply_action("sys35_quit_game")', bridge)
        self.assertIn('alicehub_s3_apply_action("sys3_quit_game")', bridge)
        self.assertIn("alicehub_ios_quit_game()", bridge)
        platform = read(IOS_PLATFORM)
        self.assertIn("void alicehub_ios_quit_game(void)", platform)
        self.assertIn(".type = SDL_QUIT", platform)
        self.assertIn("SDL_PushEvent(&event);", platform)
        ios_strings = read(IOS_APP / "en.lproj/Localizable.strings")
        for key in ("快速关闭游戏", "要关闭当前游戏吗？未保存的进度将会丢失。"):
            self.assertIn(key, ios_strings)
        for language in ("ja", "zh-Hans"):
            table = read(IOS_APP / f"{language}.lproj" / "Localizable.strings")
            for key in ("快速关闭游戏", "要关闭当前游戏吗？未保存的进度将会丢失。"):
                self.assertIn(key, table)
        zh_hant = plistlib.loads(
            (MACOS / "Resources/zh-Hant.lproj/Localizable.strings").read_bytes()
        )
        self.assertEqual(zh_hant["快速关闭游戏"], "快速關閉遊戲")

    def test_macos_bridge_asks_the_launcher_to_stop_the_owned_process(self):
        # Generated from the iOS view/bridge; the macOS quit action must stay linked
        # to the host-side session stop (the same path as the launcher's Stop button).
        self.assertIn(
            "static func closeGame(engine: ModifierEngine) { MacModifierClient.closeGame() }",
            read(MACOS / "Shared/ModifierBridge.swift"),
        )
        self.assertIn("Label(\"快速关闭游戏\"", read(MACOS / "Shared/ModifierView.swift"))
        self.assertIn("static func closeGame()", read(MACOS / "App/MacModifierClient.swift"))
        self.assertIn("static var closeGameHandler", read(MACOS / "App/MacModifierClient.swift"))
        panel = read(MACOS / "App/MacModifierPanel.swift")
        self.assertIn("MacModifierClient.closeGameHandler =", panel)
        self.assertIn("model.stop(entry.id)", panel)
        self.assertIn("MacModifierClient.closeGame()", read(MACOS / "Scripts/modifier-pages.py"))

    def test_windows_dialog_reuses_running_game_tracker_stop(self):
        xaml = read(WINUI / "RuntimeControlWindow.xaml")
        self.assertLess(
            xaml.index('x:Name="RestartGameButton"'), xaml.index('x:Name="CloseGameButton"')
        )
        code = read(WINUI / "RuntimeControlWindow.xaml.cs")
        handler = code.index("private async void CloseGameButton_Click")
        dialog = code.index("new ContentDialog", handler)
        stop = code.index("RunningGameTracker.Shared.StopRunningAsync()", handler)
        self.assertLess(dialog, stop)
        self.assertIn("CloseGameButton.Content = Strings.T(lang,", code)
        self.assertIn("要关闭当前游戏吗？未保存的进度将会丢失。", code)

    def test_linux_desktop_prompt_and_session_signal_reach_engine_launcher_stop(self):
        qml = read(LINUX_DESKTOP / "qml/pages/RuntimePage.qml")
        self.assertLess(
            qml.index("重新开始游戏…"), qml.index("快速关闭游戏…")
        )
        self.assertLess(qml.index("id: restartDialog"), qml.index("id: closeGameDialog"))
        self.assertIn("onAccepted: page.session.closeGame()", qml)
        header = read(LINUX_DESKTOP / "src/runtimecontrol.h")
        self.assertIn("Q_INVOKABLE void closeGame();", header)
        self.assertIn("void closeRequested();", header)
        self.assertIn("emit closeRequested();", read(LINUX_DESKTOP / "src/runtimecontrol.cpp"))
        launcher = read(LINUX_DESKTOP / "src/enginelauncher.cpp")
        self.assertIn("connect(session, &RuntimeSession::closeRequested, this, [this, key]() { stop(key); });", launcher)

    def test_web_button_confirms_then_uses_exit_to_library(self):
        html = read(WEB / "index.html")
        self.assertLess(html.index('id="btn-mod-restart"'), html.index('id="btn-mod-close"'))
        app = read(WEB / "js/app.js")
        handler = app.index("els.btnModClose?.addEventListener")
        self.assertIn("state.modConfirmClose", app[handler:handler + 700])
        self.assertIn("await exitToLibrary();", app[handler:handler + 900])
        i18n = read(WEB / "js/i18n.js")
        for key in ("'mod.close':", "'mod.closeConfirm':"):
            self.assertEqual(i18n.count(key), 3, key)

    def test_switch_and_steam_deck_runtime_menus_close_below_restart(self):
        system4 = read(HUB / "runtime_menu_system4.c")
        self.assertIn("RESTART_GAME, CLOSE_GAME", system4)
        self.assertIn('switch_menu_tr_lang(lang, "关闭游戏", "ゲームを終了", "Close game")', system4)
        self.assertIn("SDL_QUIT", system4[system4.index("action == CLOSE_GAME"):])
        system35 = read(HUB / "runtime_menu_system35.c")
        self.assertIn("RESTART_GAME = 4,\n    CLOSE_GAME = 5,", system35)
        self.assertIn('xsystem35_modifier_apply_action("sys35_quit_game")', system35)
        system3 = read(HUB / "runtime_menu_system3.cpp")
        self.assertIn("RESTART_GAME = 1,\n    CLOSE_GAME = 2,", system3)
        self.assertIn('system3_modifier_apply_action("sys3_quit_game")', system3)
        for source in (system4, system35, system3):
            close_row = source.index("关闭游戏")
            window = source[close_row - 200:close_row + 250]
            self.assertIn(".confirm = true", window)
            self.assertIn(".close_after = true", window)

    def test_engine_modifier_actions_use_the_existing_direct_quit_calls(self):
        sys35 = read(REPO / "xsystem35/src/escalayer_modifier.c")
        self.assertIn('strcmp(action, "sys35_quit_game") == 0', sys35)
        self.assertIn("pending_quit = true;", sys35)
        tick = sys35[sys35.index("void escalayer_modifier_tick(void)"):]
        self.assertIn("if (pending_quit)", tick)
        self.assertIn("nact_quit(false);", tick[:tick.index("if (pending_restart)")])
        sys3 = read(REPO / "cmake/system3/system3_modifier.cpp")
        self.assertIn('std::strcmp(action_spec, "sys3_quit_game") == 0', sys3)
        self.assertIn("if (g_pending_quit)", sys3)
        self.assertIn("nact->quit(0);", sys3)


if __name__ == "__main__":
    unittest.main()
