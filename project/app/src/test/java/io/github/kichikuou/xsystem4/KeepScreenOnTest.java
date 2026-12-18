package io.github.kichikuou.xsystem4;

import android.app.Activity;
import android.content.Context;
import android.view.WindowManager;
import android.widget.Switch;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

import static org.junit.Assert.*;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class KeepScreenOnTest {
    @Test public void settingDefaultsOnAndTogglesFromSettingsRow() {
        Context context = RuntimeEnvironment.getApplication();
        try (ActivityController<SettingsActivity> controller =
                     Robolectric.buildActivity(SettingsActivity.class).setup()) {
            SettingsActivity activity = controller.get();
            Switch toggle = activity.findViewById(R.id.switch_settings_keep_screen_on);
            assertTrue(toggle.isChecked());
            assertTrue(DeveloperConfig.INSTANCE.load(context).getKeepScreenOn());

            activity.findViewById(R.id.row_settings_keep_screen_on).performClick();
            assertFalse(toggle.isChecked());
            assertFalse(DeveloperConfig.INSTANCE.load(context).getKeepScreenOn());

            activity.findViewById(R.id.row_settings_keep_screen_on).performClick();
            assertTrue(toggle.isChecked());
            assertTrue(DeveloperConfig.INSTANCE.load(context).getKeepScreenOn());
        }
    }

    @Test public void keepScreenOnFlagFollowsSetting() {
        try (ActivityController<Activity> controller = Robolectric.buildActivity(Activity.class).setup()) {
            Activity activity = controller.get();
            int flag = WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON;

            GameScreenOn.INSTANCE.apply(activity.getWindow(), false);
            assertEquals(0, activity.getWindow().getAttributes().flags & flag);

            GameScreenOn.INSTANCE.apply(activity.getWindow(), true);
            assertNotEquals(0, activity.getWindow().getAttributes().flags & flag);
        }
    }

    @Test public void resettingDeveloperOptionsPreservesKeepScreenOn() throws Exception {
        Context context = RuntimeEnvironment.getApplication();
        File file = new File(context.getFilesDir(), "developer_settings.json");
        byte[] json = "{\"target_fps\":120,\"keep_screen_on\":false}".getBytes(StandardCharsets.UTF_8);
        Files.write(file.toPath(), json);

        DeveloperConfig.INSTANCE.reset(context);
        DeveloperConfig.Config reset = DeveloperConfig.INSTANCE.load(context);
        assertEquals(120, reset.getTargetFps());
        assertFalse(reset.getKeepScreenOn());
    }
}