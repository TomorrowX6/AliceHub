package io.github.kichikuou.xsystem4;

import android.app.Activity;
import android.content.Intent;
import android.view.View;
import android.widget.ListAdapter;
import android.widget.ListView;
import android.widget.TextView;

import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.Shadows;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowEnvironment;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class AndroidEngineBadgeTest {
    @Before
    public void setUp() {
        ShadowEnvironment.setExternalStorageState(android.os.Environment.MEDIA_MOUNTED);
        Activity probe = Robolectric.buildActivity(Activity.class).setup().get();
        probe.getSharedPreferences("alicehub_settings", 0).edit().clear().commit();
        AppSettings.INSTANCE.completeOnboarding(probe, false);
        AppSettings.INSTANCE.setUpdateCheckEnabled(probe, false);
    }

    @Test
    public void perGameHeaderShowsTheEngineVersionCapsule() {
        int system4Color = assertHubBadge(GameCatalog.ID_RANCE10, "System 4");
        int system35Color = assertHubBadge(GameCatalog.ID_KICHIKUOU, "System 3.5");
        int system13Color = assertHubBadge(GameCatalog.ID_RANCE41, "System 1-3");
        assertNotEquals(system4Color, system35Color);
        assertNotEquals(system4Color, system13Color);
        assertNotEquals(system35Color, system13Color);
    }

    @Test
    public void homeRowsShowTheEngineVersionCapsuleNextToTheOtherBadges() {
        try (ActivityController<LauncherActivity> controller =
                     Robolectric.buildActivity(LauncherActivity.class).setup()) {
            LauncherActivity launcher = controller.get();
            Shadows.shadowOf(android.os.Looper.getMainLooper()).idle();
            ListView list = launcher.findViewById(R.id.list);
            ListAdapter adapter = list.getAdapter();
            assertNotNull(adapter);
            int checked = 0;
            for (int i = 0; i < adapter.getCount(); i++) {
                Object item = adapter.getItem(i);
                if (!(item instanceof GameSelectEntry)) continue;
                GameSelectEntry entry = (GameSelectEntry) item;
                View row = adapter.getView(i, null, list);
                TextView engineBadge = row.findViewById(R.id.engine_badge);
                assertNotNull(engineBadge);
                GameEngine engine = GameCatalog.INSTANCE.resolveEngine(entry.getDescriptor(), entry.getPrimaryItem());
                assertEquals(expectedBadge(engine), engineBadge.getText().toString());
                int expectedFg = launcher.getColor(engine == GameEngine.SYSTEM4
                        ? R.color.tone_info_fg : engine == GameEngine.SYSTEM35
                        ? R.color.tone_success_fg : R.color.tone_warning_fg);
                assertEquals("each engine has its own badge color", expectedFg, engineBadge.getCurrentTextColor());
                checked++;
            }
            assertTrue("expected at least one game row", checked > 0);
        }
    }

    @Test
    @Config(sdk = 34, qualifiers = "w360dp-h640dp-xhdpi")
    public void favoriteStarDoesNotConsumeTheBadgeRowWidth() {
        Activity host = Robolectric.buildActivity(Activity.class).setup().get();
        host.setTheme(R.style.Theme_Launcher);

        View withoutStar = android.view.LayoutInflater.from(host).inflate(R.layout.launcher_item, null);
        View withStar = android.view.LayoutInflater.from(host).inflate(R.layout.launcher_item, null);
        for (View row : new View[]{withoutStar, withStar}) {
            ((TextView) row.findViewById(R.id.status_badge)).setText(host.getString(R.string.game_status_installed));
            ((TextView) row.findViewById(R.id.translation_badge)).setText(host.getString(R.string.game_translation_cn));
            ((TextView) row.findViewById(R.id.engine_badge)).setText("System 4");
        }
        withoutStar.findViewById(R.id.favorite_star).setVisibility(View.GONE);
        withStar.findViewById(R.id.favorite_star).setVisibility(View.VISIBLE);
        int width = host.getResources().getDisplayMetrics().widthPixels;
        for (View row : new View[]{withoutStar, withStar}) {
            row.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED));
        }
        int widthWithoutStar = withoutStar.findViewById(R.id.badge_row).getMeasuredWidth();
        int widthWithStar = withStar.findViewById(R.id.badge_row).getMeasuredWidth();
        assertTrue(widthWithStar > 0);
        assertEquals("the star lives in the title row and must not shrink the badge row",
                widthWithoutStar, widthWithStar);
    }

    private static int assertHubBadge(String gameId, String expectedLabel) {
        Intent intent = new Intent();
        intent.putExtra(GameHubActivity.EXTRA_GAME_ID, gameId);
        try (ActivityController<GameHubActivity> controller =
                     Robolectric.buildActivity(GameHubActivity.class, intent).setup()) {
            TextView badge = controller.get().findViewById(R.id.hub_engine_badge);
            assertNotNull(badge);
            assertEquals(expectedLabel, badge.getText().toString());
            return badge.getCurrentTextColor();
        }
    }

    private static String expectedBadge(GameEngine engine) {
        switch (engine) {
            case SYSTEM4: return "System 4";
            case SYSTEM35: return "System 3.5";
            default: return "System 1-3";
        }
    }
}
