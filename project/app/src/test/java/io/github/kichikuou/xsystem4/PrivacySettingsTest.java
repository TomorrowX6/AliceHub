package io.github.kichikuou.xsystem4;

import android.app.AlertDialog;
import android.content.Context;
import android.view.View;
import android.view.WindowManager;
import android.widget.Switch;

import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.ConscryptMode;
import org.robolectric.shadows.ShadowAlertDialog;
import org.robolectric.shadows.ShadowLooper;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
@ConscryptMode(ConscryptMode.Mode.OFF)
public class PrivacySettingsTest {

    private Context context;

    @Before
    public void setUp() {
        context = RuntimeEnvironment.getApplication();
        PrivacyPreferences.INSTANCE.disableAppLock(context);
        PrivacyPreferences.INSTANCE.setSecureScreenEnabled(context, false);
        PrivacySessionController.INSTANCE.resetForTesting();
    }

    @After
    public void tearDown() {
        PrivacyPreferences.INSTANCE.disableAppLock(context);
        PrivacyPreferences.INSTANCE.setSecureScreenEnabled(context, false);
        PrivacySessionController.INSTANCE.resetForTesting();
    }

    @Test
    public void patternIntermediateDotExpansionAndSaltedSha256Verification() {
        assertEquals(Integer.valueOf(1), PrivacyPreferences.INSTANCE.intermediateDot(0, 2));
        assertEquals(Integer.valueOf(4), PrivacyPreferences.INSTANCE.intermediateDot(0, 8));
        assertEquals(Integer.valueOf(4), PrivacyPreferences.INSTANCE.intermediateDot(2, 6));
        assertEquals(Integer.valueOf(3), PrivacyPreferences.INSTANCE.intermediateDot(0, 6));
        assertNull(PrivacyPreferences.INSTANCE.intermediateDot(0, 5));

        List<Integer> normalized = PrivacyPreferences.INSTANCE.normalizePattern(Arrays.asList(0, 2, 8));
        assertEquals(Arrays.asList(0, 1, 2, 5, 8), normalized);

        assertFalse(PrivacyPreferences.INSTANCE.savePatternAndEnable(context, Arrays.asList(0, 1, 2)));
        assertFalse(PrivacyPreferences.INSTANCE.isAppLockEnabled(context));

        assertTrue(PrivacyPreferences.INSTANCE.savePatternAndEnable(context, Arrays.asList(0, 1, 2, 5)));
        assertTrue(PrivacyPreferences.INSTANCE.isAppLockEnabled(context));
        assertTrue(PrivacyPreferences.INSTANCE.verifyPattern(context, Arrays.asList(0, 2, 5))); // expands 0->2 to 0-1-2
        assertFalse(PrivacyPreferences.INSTANCE.verifyPattern(context, Arrays.asList(0, 1, 2, 4)));

        PrivacyPreferences.INSTANCE.disableAppLock(context);
        assertFalse(PrivacyPreferences.INSTANCE.isAppLockEnabled(context));
        assertFalse(PrivacyPreferences.INSTANCE.hasPattern(context));
    }

    @Test
    public void privacyPopupHasOnlySecureScreenAndAppLockNoNotificationToggle() {
        ActivityController<SettingsActivity> controller = Robolectric.buildActivity(SettingsActivity.class)
                .create().start().resume();
        SettingsActivity activity = controller.get();
        ShadowLooper.idleMainLooper();

        View row = activity.findViewById(R.id.row_settings_privacy);
        assertNotNull(row);
        row.performClick();
        ShadowLooper.idleMainLooper();

        AlertDialog dialog = ShadowAlertDialog.getLatestAlertDialog();
        assertNotNull("Expected privacy settings popup dialog", dialog);

        View secureCard = dialog.findViewById(R.id.privacy_card_secure_screen);
        Switch secureSwitch = dialog.findViewById(R.id.privacy_switch_secure_screen);
        View appLockCard = dialog.findViewById(R.id.privacy_card_app_lock);
        Switch appLockSwitch = dialog.findViewById(R.id.privacy_switch_app_lock);
        View changeRow = dialog.findViewById(R.id.privacy_row_change_pattern);

        assertNotNull(secureCard);
        assertNotNull(secureSwitch);
        assertNotNull(appLockCard);
        assertNotNull(appLockSwitch);
        assertEquals(View.GONE, changeRow.getVisibility());

        // Ensure no notification hiding toggle exists in the popup
        ArrayList<View> notifMatches = new ArrayList<>();
        dialog.getWindow().getDecorView().findViewsWithText(notifMatches, "notification", View.FIND_VIEWS_WITH_TEXT);
        assertTrue("Notification hiding option must not be included", notifMatches.isEmpty());

        // Toggle Secure Screen ON -> FLAG_SECURE applied immediately to activity & dialog
        secureCard.performClick();
        ShadowLooper.idleMainLooper();
        assertTrue(PrivacyPreferences.INSTANCE.isSecureScreenEnabled(context));
        assertTrue(secureSwitch.isChecked());
        int actFlags = activity.getWindow().getAttributes().flags;
        assertTrue((actFlags & WindowManager.LayoutParams.FLAG_SECURE) != 0);

        // Toggle App Lock ON -> draw & confirm pattern
        appLockCard.performClick();
        ShadowLooper.idleMainLooper();
        AlertDialog patternDialog = ShadowAlertDialog.getLatestAlertDialog();
        assertNotNull(patternDialog);
        PatternLockView patternView = patternDialog.findViewById(R.id.privacy_pattern_view);
        assertNotNull(patternView);

        // Step 1: draw 0-1-2-5, Step 2: confirm 0-1-2-5
        patternView.simulatePattern(Arrays.asList(0, 1, 2, 5));
        ShadowLooper.idleMainLooper();
        patternView.simulatePattern(Arrays.asList(0, 1, 2, 5));
        ShadowLooper.idleMainLooper();

        assertTrue(PrivacyPreferences.INSTANCE.isAppLockEnabled(context));
        assertTrue(appLockSwitch.isChecked());
        assertEquals(View.VISIBLE, changeRow.getVisibility());
        assertFalse(PrivacySessionController.INSTANCE.isLocked(context));
    }

    @Test
    public void appLockActivityUnlocksWithCorrectPatternAndRejectsWrongPattern() {
        assertTrue(PrivacyPreferences.INSTANCE.savePatternAndEnable(context, Arrays.asList(0, 3, 6, 7)));
        PrivacySessionController.INSTANCE.markLocked();
        assertTrue(PrivacySessionController.INSTANCE.isLocked(context));

        ActivityController<AppLockActivity> lockController = Robolectric.buildActivity(AppLockActivity.class)
                .create().start().resume();
        AppLockActivity lockActivity = lockController.get();
        int lockFlags = lockActivity.getWindow().getAttributes().flags;
        assertTrue((lockFlags & WindowManager.LayoutParams.FLAG_SECURE) != 0);

        PatternLockView patternView = lockActivity.findViewById(R.id.privacy_pattern_view);
        assertNotNull(patternView);

        // Wrong pattern stays locked
        patternView.simulatePattern(Arrays.asList(0, 1, 2, 5));
        ShadowLooper.idleMainLooper();
        assertTrue(PrivacySessionController.INSTANCE.isLocked(context));
        assertFalse(lockActivity.isFinishing());

        // Correct pattern unlocks and finishes
        patternView.simulatePattern(Arrays.asList(0, 3, 6, 7));
        ShadowLooper.idleMainLooper();
        assertFalse(PrivacySessionController.INSTANCE.isLocked(context));
        assertTrue(lockActivity.isFinishing());
    }

    @Test
    public void multiProcessGameTransitionAndUnlockNeverLoopsAndRelocksOnBackground() {
        assertTrue(PrivacyPreferences.INSTANCE.savePatternAndEnable(context, Arrays.asList(0, 1, 2, 5)));
        PrivacySessionController.INSTANCE.resetForTesting(context);

        final int mainPid = 1001;
        final int gamePid = 2002;
        final int[] currentPid = {mainPid};
        final long[] nowMs = {10_000L};
        final java.util.Set<Integer> livePids = new java.util.HashSet<>(Arrays.asList(mainPid, gamePid));

        PrivacySessionController.INSTANCE.setProcessIdProvider$app_debug(() -> currentPid[0]);
        PrivacySessionController.INSTANCE.setElapsedRealtimeProvider$app_debug(() -> nowMs[0]);
        PrivacySessionController.INSTANCE.setLiveProcessIdsProvider$app_debug(c -> livePids);

        // Cold start in main: locked until unlocked
        PrivacySessionController.INSTANCE.onProcessForegroundChanged$app_debug(context, true);
        assertTrue(PrivacySessionController.INSTANCE.isLocked(context));
        PrivacySessionController.INSTANCE.markUnlocked(context);
        assertFalse(PrivacySessionController.INSTANCE.isLocked(context));

        // Main launches :game (handoff + :game starts before or after main stops)
        PrivacySessionController.INSTANCE.markProcessHandoff(context);
        currentPid[0] = mainPid;
        PrivacySessionController.INSTANCE.onProcessForegroundChanged$app_debug(context, false);
        nowMs[0] += 100L;
        currentPid[0] = gamePid;
        PrivacySessionController.INSTANCE.onProcessForegroundChanged$app_debug(context, true);
        assertFalse(":game must remain unlocked after handoff from main", PrivacySessionController.INSTANCE.isLocked(context));

        // User sends :game to background (neither process foreground) -> must lock
        nowMs[0] += 5_000L;
        currentPid[0] = gamePid;
        PrivacySessionController.INSTANCE.onProcessForegroundChanged$app_debug(context, false);
        assertTrue("Backgrounding all processes must re-arm app lock", PrivacySessionController.INSTANCE.isLocked(context));

        // Returning to :game sees locked, launches AppLockActivity in main, unlocks in main, returns to :game
        nowMs[0] += 1_000L;
        currentPid[0] = gamePid;
        PrivacySessionController.INSTANCE.onProcessForegroundChanged$app_debug(context, true);
        assertTrue(PrivacySessionController.INSTANCE.isLocked(context));

        currentPid[0] = mainPid;
        PrivacySessionController.INSTANCE.onProcessForegroundChanged$app_debug(context, true);
        currentPid[0] = gamePid;
        PrivacySessionController.INSTANCE.onProcessForegroundChanged$app_debug(context, false);
        currentPid[0] = mainPid;
        PrivacySessionController.INSTANCE.markUnlocked(context);
        assertFalse(PrivacySessionController.INSTANCE.isLocked(context));

        // AppLockActivity finishes -> :game resumes, main stops -> :game stays unlocked (no infinite loop!)
        nowMs[0] += 100L;
        currentPid[0] = gamePid;
        PrivacySessionController.INSTANCE.onProcessForegroundChanged$app_debug(context, true);
        currentPid[0] = mainPid;
        PrivacySessionController.INSTANCE.onProcessForegroundChanged$app_debug(context, false);
        assertFalse(":game must not re-lock when AppLockActivity finishes in main",
                PrivacySessionController.INSTANCE.isLocked(context));

        // If :game process is SIGKILLed without onStop, a fresh process launch must re-lock
        livePids.remove(gamePid);
        nowMs[0] += 5_000L;
        currentPid[0] = mainPid;
        assertTrue("Cold restart after dead foreground PID must require unlock",
                PrivacySessionController.INSTANCE.isLocked(context));
    }

    @Test
    public void crossProcessPrivacyConfigFileBypassesStaleSharedPreferencesAndMigratesLegacy() {
        // Delete cross-process file and seed legacy SharedPreferences to verify migration
        PrivacyPreferences.INSTANCE.configFile$app_debug(context).delete();
        context.getSharedPreferences("alicehub_privacy", Context.MODE_PRIVATE)
                .edit()
                .putBoolean("secure_screen", true)
                .commit();
        assertTrue(PrivacyPreferences.INSTANCE.isSecureScreenEnabled(context));
        assertTrue(PrivacyPreferences.INSTANCE.configFile$app_debug(context).isFile());

        // Clear SharedPreferences to simulate a stale/divergent process cache: file remains authoritative
        context.getSharedPreferences("alicehub_privacy", Context.MODE_PRIVATE).edit().clear().commit();
        assertTrue(PrivacyPreferences.INSTANCE.isSecureScreenEnabled(context));

        PrivacyPreferences.INSTANCE.setSecureScreenEnabled(context, false);
        assertFalse(PrivacyPreferences.INSTANCE.isSecureScreenEnabled(context));
    }

    @Test
    public void pendingExitUploadQueuePreservesPreviousGameAcrossSwitches() {
        WebDavSaveSync.INSTANCE.saveConfig(context, new WebDavConfig(
                true,
                true,
                "https://dav.example.com/dav",
                "alice",
                "secret",
                "/AliceHub/Saves",
                0L,
                true,
                java.util.Collections.emptySet(),
                SyncProtocol.WEBDAV,
                "",
                "",
                false
        ));
        java.io.File saveA = new java.io.File(context.getFilesDir(), "saves/GameA");
        java.io.File saveB = new java.io.File(context.getFilesDir(), "saves/GameB");
        saveA.mkdirs();
        saveB.mkdirs();

        WebDavSaveSync.INSTANCE.markGameSessionStarted(context, saveA);
        WebDavSaveSync.INSTANCE.markGameSessionStarted(context, saveB);
        List<String> pending = WebDavSaveSync.INSTANCE.pendingUploadPathsForTesting$app_debug(context);
        assertEquals(Arrays.asList(saveA.getAbsolutePath(), saveB.getAbsolutePath()), pending);

        // Re-marking GameA deduplicates instead of duplicating and moves it to the tail
        WebDavSaveSync.INSTANCE.markGameSessionStarted(context, saveA);
        List<String> deduped = WebDavSaveSync.INSTANCE.pendingUploadPathsForTesting$app_debug(context);
        assertEquals(Arrays.asList(saveB.getAbsolutePath(), saveA.getAbsolutePath()), deduped);
        WebDavSaveSync.INSTANCE.clearConfig(context);
    }
}
