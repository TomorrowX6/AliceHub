package io.github.kichikuou.xsystem4;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ActivityInfo;

import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.Shadows;
import org.robolectric.annotation.Config;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class AndroidGameWindowTest {
    @Rule
    public TemporaryFolder tmp = new TemporaryFolder();

    @Test
    public void gameActivityUsesItsOwnTaskForRecentsAndMultiWindow() throws Exception {
        Context context = RuntimeEnvironment.getApplication();
        ActivityInfo game = context.getPackageManager().getActivityInfo(
                new ComponentName(context, XSystem4Activity.class), 0);
        ActivityInfo launcher = context.getPackageManager().getActivityInfo(
                new ComponentName(context, LauncherActivity.class), 0);

        assertEquals(context.getPackageName() + ".game", game.taskAffinity);
        assertNotEquals(launcher.taskAffinity, game.taskAffinity);
        assertEquals(ActivityInfo.LAUNCH_SINGLE_TASK, game.launchMode);
    }

    @Test
    public void launchingGameOpensItInASeparateReusableTask() throws Exception {
        Context context = RuntimeEnvironment.getApplication();
        File gameDir = tmp.newFolder("WindowGame");
        write(new File(gameDir, "System40.ini"),
                "GameName = \"Window Test\"\nCodeName = \"Test.ain\"\n");
        write(new File(gameDir, "Test.ain"), "x");

        Item item = Item.Companion.fromDirectory(gameDir, tmp.getRoot(), context);
        GameHubActivity activity = Robolectric.buildActivity(GameHubActivity.class).create().get();
        GameCatalog.INSTANCE.launchGameItem(activity, item);
        Intent launched = Shadows.shadowOf(activity).getNextStartedActivity();
        assertNotNull(launched);

        assertTrue((launched.getFlags() & Intent.FLAG_ACTIVITY_NEW_TASK) != 0);
        assertTrue((launched.getFlags() & Intent.FLAG_ACTIVITY_SINGLE_TOP) != 0);
        assertFalse((launched.getFlags() & Intent.FLAG_ACTIVITY_MULTIPLE_TASK) != 0);
    }

    private static void write(File file, String text) throws Exception {
        File parent = file.getParentFile();
        if (parent != null) parent.mkdirs();
        Files.write(file.toPath(), text.getBytes(StandardCharsets.UTF_8));
    }
}
