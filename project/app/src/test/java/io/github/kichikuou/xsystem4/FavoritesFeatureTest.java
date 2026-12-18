package io.github.kichikuou.xsystem4;

import android.app.Activity;
import android.content.Intent;
import android.os.Looper;
import android.view.Menu;
import android.view.MenuItem;
import android.view.View;
import android.widget.EditText;
import android.widget.ListAdapter;
import android.widget.ListView;
import android.widget.PopupMenu;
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
import org.robolectric.shadows.ShadowToast;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Set;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class FavoritesFeatureTest {

    @Before
    public void setUp() {
        ShadowEnvironment.setExternalStorageState(android.os.Environment.MEDIA_MOUNTED);
        Activity activity = Robolectric.buildActivity(Activity.class).setup().get();
        activity.getSharedPreferences("alicehub_settings", 0).edit().clear().commit();
        AppSettings.INSTANCE.completeOnboarding(activity, false);
        AppSettings.INSTANCE.setUpdateCheckEnabled(activity, false);
    }

    @Test
    public void appSettingsFavoritesToggleAndPersistence() {
        Activity activity = Robolectric.buildActivity(Activity.class).setup().get();
        assertTrue(AppSettings.INSTANCE.getFavoriteGameIds(activity).isEmpty());
        assertFalse(AppSettings.INSTANCE.isGameFavorite(activity, GameCatalog.ID_RANCE10));

        assertTrue(AppSettings.INSTANCE.toggleFavoriteGame(activity, GameCatalog.ID_RANCE10));
        assertTrue(AppSettings.INSTANCE.isGameFavorite(activity, GameCatalog.ID_RANCE10));
        assertEquals(Collections.singleton(GameCatalog.ID_RANCE10),
                AppSettings.INSTANCE.getFavoriteGameIds(activity));

        assertTrue(AppSettings.INSTANCE.toggleFavoriteGame(activity, GameCatalog.ID_SENGOKU_RANCE));
        Set<String> both = AppSettings.INSTANCE.getFavoriteGameIds(activity);
        assertEquals(2, both.size());
        assertTrue(both.contains(GameCatalog.ID_RANCE10));
        assertTrue(both.contains(GameCatalog.ID_SENGOKU_RANCE));

        // Toggling off removes only the specified game.
        assertFalse(AppSettings.INSTANCE.toggleFavoriteGame(activity, GameCatalog.ID_RANCE10));
        assertFalse(AppSettings.INSTANCE.isGameFavorite(activity, GameCatalog.ID_RANCE10));
        assertTrue(AppSettings.INSTANCE.isGameFavorite(activity, GameCatalog.ID_SENGOKU_RANCE));

        // Blank IDs are ignored safely.
        assertFalse(AppSettings.INSTANCE.toggleFavoriteGame(activity, "   "));
        assertFalse(AppSettings.INSTANCE.isGameFavorite(activity, "   "));

        // Non-blank custom IDs with trailing spaces remain distinct from their untrimmed counterparts.
        String spacedId = GameCatalog.PREFIX_CUSTOM + "Indie Game ";
        String plainId = GameCatalog.PREFIX_CUSTOM + "Indie Game";
        assertTrue(AppSettings.INSTANCE.toggleFavoriteGame(activity, spacedId));
        assertTrue(AppSettings.INSTANCE.isGameFavorite(activity, spacedId));
        assertFalse(AppSettings.INSTANCE.isGameFavorite(activity, plainId));
        assertTrue(AppSettings.INSTANCE.getFavoriteGameIds(activity).contains(spacedId));
        assertFalse(AppSettings.INSTANCE.getFavoriteGameIds(activity).contains(plainId));
    }

    @Test
    public void reclassifiedCustomInstallationMigratesFavoriteAndClearsObsoleteKeyOnUnstar() {
        Activity activity = Robolectric.buildActivity(Activity.class).setup().get();
        String legacyCustomId = GameCatalog.PREFIX_CUSTOM + "AmbiguousGame";
        AppSettings.INSTANCE.setGameFavorite(activity, legacyCustomId, true);
        assertTrue(AppSettings.INSTANCE.isGameFavorite(activity, legacyCustomId));

        java.io.File gameDir = new java.io.File(activity.getFilesDir(), "AmbiguousGame");
        Item reclassifiedItem = new Item("AmbiguousGame", gameDir, activity.getFilesDir(), null, null, null);
        GameDescriptor escaDescriptor = GameCatalog.INSTANCE.descriptorFor(activity, GameCatalog.ID_ESCALAYER_REBOOT, null);
        GameSelectEntry reclassifiedEntry = new GameSelectEntry(
                escaDescriptor,
                Collections.singletonList(reclassifiedItem),
                reclassifiedItem
        );

        assertTrue(AppSettings.INSTANCE.migrateReclassifiedFavorites(
                activity, Collections.singletonList(reclassifiedEntry)));
        assertTrue(AppSettings.INSTANCE.isGameFavorite(activity, GameCatalog.ID_ESCALAYER_REBOOT));
        assertFalse(AppSettings.INSTANCE.isGameFavorite(activity, legacyCustomId));

        // Unstarring the migrated catalog entry leaves no obsolete custom favorite key behind.
        assertFalse(AppSettings.INSTANCE.toggleFavoriteGame(activity, GameCatalog.ID_ESCALAYER_REBOOT));
        assertFalse(AppSettings.INSTANCE.isGameFavorite(activity, GameCatalog.ID_ESCALAYER_REBOOT));
        assertTrue(AppSettings.INSTANCE.getFavoriteGameIds(activity).isEmpty());
    }

    @Test
    public void gameHubMenuPlacesFavoriteLeftOfDeleteAndTogglesState() {
        Intent intent = new Intent();
        intent.putExtra(GameHubActivity.EXTRA_GAME_ID, GameCatalog.ID_RANCE10);
        try (ActivityController<GameHubActivity> controller =
                     Robolectric.buildActivity(GameHubActivity.class, intent).setup()) {
            GameHubActivity hub = controller.get();
            Menu menu = new PopupMenu(hub, new View(hub)).getMenu();
            assertTrue(hub.onCreateOptionsMenu(menu));
            assertTrue(hub.onPrepareOptionsMenu(menu));

            assertEquals(R.id.menu_favorite, menu.getItem(0).getItemId());
            assertEquals(R.id.menu_delete, menu.getItem(1).getItemId());

            MenuItem favItem = menu.findItem(R.id.menu_favorite);
            assertTrue(favItem.isVisible());
            assertEquals(hub.getString(R.string.action_favorite), favItem.getTitle().toString());

            // Clicking favorite adds the game and updates menu title + toast.
            assertTrue(hub.onOptionsItemSelected(favItem));
            Shadows.shadowOf(Looper.getMainLooper()).idle();
            assertTrue(AppSettings.INSTANCE.isGameFavorite(hub, GameCatalog.ID_RANCE10));
            assertEquals(hub.getString(R.string.favorite_added_toast), ShadowToast.getTextOfLatestToast());

            assertTrue(hub.onPrepareOptionsMenu(menu));
            assertEquals(hub.getString(R.string.action_unfavorite), favItem.getTitle().toString());

            // Clicking again removes favorite.
            assertTrue(hub.onOptionsItemSelected(favItem));
            Shadows.shadowOf(Looper.getMainLooper()).idle();
            assertFalse(AppSettings.INSTANCE.isGameFavorite(hub, GameCatalog.ID_RANCE10));
            assertEquals(hub.getString(R.string.favorite_removed_toast), ShadowToast.getTextOfLatestToast());
        }
    }

    @Test
    public void favoritingShowsAStarWithoutPinningOrDuplicatingTheGame() {
        try (ActivityController<LauncherActivity> controller =
                     Robolectric.buildActivity(LauncherActivity.class).setup()) {
            LauncherActivity launcher = controller.get();
            ListView listView = launcher.findViewById(R.id.list);
            ListAdapter adapter = listView.getAdapter();
            assertNotNull(adapter);

            int totalGames = adapter.getCount();
            assertTrue(totalGames > 2);
            List<String> originalOrder = new ArrayList<>();
            int firstIndex = -1, secondIndex = -1;
            for (int i = 0; i < adapter.getCount(); i++) {
                Object item = adapter.getItem(i);
                assertTrue("favorites must not insert section headers", item instanceof GameSelectEntry);
                String id = ((GameSelectEntry) item).getDescriptor().getId();
                originalOrder.add(id);
                if (GameCatalog.ID_EVENICLE.equals(id)) firstIndex = i;
                if (GameCatalog.ID_SENGOKU_RANCE.equals(id)) secondIndex = i;
            }
            assertTrue(firstIndex >= 0 && secondIndex >= 0);
            assertEquals(View.GONE, adapter.getView(firstIndex, null, listView)
                    .findViewById(R.id.favorite_star).getVisibility());

            AppSettings.INSTANCE.setGameFavorite(launcher, GameCatalog.ID_EVENICLE, true);
            AppSettings.INSTANCE.setGameFavorite(launcher, GameCatalog.ID_SENGOKU_RANCE, true);
            controller.pause().resume();
            Shadows.shadowOf(Looper.getMainLooper()).idle();

            assertEquals("favoriting must not add headers or duplicate rows", totalGames, adapter.getCount());
            List<String> afterOrder = new ArrayList<>();
            for (int i = 0; i < adapter.getCount(); i++) {
                afterOrder.add(((GameSelectEntry) adapter.getItem(i)).getDescriptor().getId());
            }
            assertEquals("favoriting must not pin or reorder games", originalOrder, afterOrder);
            for (int i = 0; i < adapter.getCount(); i++) {
                String id = afterOrder.get(i);
                View row = adapter.getView(i, null, listView);
                android.widget.ImageView star = row.findViewById(R.id.favorite_star);
                assertNotNull("every game row must have the favorite star", star);
                boolean expected = GameCatalog.ID_EVENICLE.equals(id) || GameCatalog.ID_SENGOKU_RANCE.equals(id);
                assertEquals(expected ? View.VISIBLE : View.GONE, star.getVisibility());
            }

            // The favorites-only filter still lists the starred games, each with its star.
            TextView chipFav = launcher.findViewById(R.id.filter_chip_favorites);
            chipFav.performClick();
            assertEquals(2, adapter.getCount());
            assertTrue(adapter.getItem(0) instanceof GameSelectEntry);
            for (int i = 0; i < adapter.getCount(); i++) {
                View row = adapter.getView(i, null, listView);
                assertEquals(View.VISIBLE, row.findViewById(R.id.favorite_star).getVisibility());
            }
            TextView chipAll = launcher.findViewById(R.id.filter_chip_all);
            chipAll.performClick();

            // Search finds a favorited game as a normal row, still marked with its star.
            EditText searchInput = launcher.findViewById(R.id.search_input);
            searchInput.setText("sengokurance");
            Shadows.shadowOf(Looper.getMainLooper()).idleFor(150, java.util.concurrent.TimeUnit.MILLISECONDS);
            assertEquals(1, adapter.getCount());
            assertEquals(GameCatalog.ID_SENGOKU_RANCE,
                    ((GameSelectEntry) adapter.getItem(0)).getDescriptor().getId());
            assertEquals(View.VISIBLE, adapter.getView(0, null, listView)
                    .findViewById(R.id.favorite_star).getVisibility());
            searchInput.setText("");
            Shadows.shadowOf(Looper.getMainLooper()).idleFor(150, java.util.concurrent.TimeUnit.MILLISECONDS);

            // Unstarring hides the stars again; the flat list keeps its original order.
            AppSettings.INSTANCE.setGameFavorite(launcher, GameCatalog.ID_EVENICLE, false);
            AppSettings.INSTANCE.setGameFavorite(launcher, GameCatalog.ID_SENGOKU_RANCE, false);
            controller.pause().resume();
            Shadows.shadowOf(Looper.getMainLooper()).idle();
            assertEquals(totalGames, adapter.getCount());
            List<String> unfavoritedOrder = new ArrayList<>();
            for (int i = 0; i < adapter.getCount(); i++) {
                unfavoritedOrder.add(((GameSelectEntry) adapter.getItem(i)).getDescriptor().getId());
            }
            assertEquals(originalOrder, unfavoritedOrder);
            assertEquals(View.GONE, adapter.getView(firstIndex, null, listView)
                    .findViewById(R.id.favorite_star).getVisibility());
            assertEquals(View.GONE, adapter.getView(secondIndex, null, listView)
                    .findViewById(R.id.favorite_star).getVisibility());
        }
    }
}
