package io.github.kichikuou.xsystem4;

import android.app.Activity;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.widget.Button;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class LauncherAccentTest {
    @Test
    @Config(qualifiers = "notnight")
    public void day() { verifyCatalog(); }

    @Test
    @Config(qualifiers = "night")
    public void night() { verifyCatalog(); }

    private void verifyCatalog() {
        Activity activity = Robolectric.buildActivity(Activity.class).setup().get();
        activity.setTheme(R.style.Theme_Launcher);
        Button button = new Button(activity);
        UiKit kit = UiKit.INSTANCE;
        for (String id : GameCatalog.builtInSelectOrder()) {
            int accent = GameCatalog.INSTANCE.descriptorFor(activity, id, null).getAccentColor();
            assertReadable(id, kit.contrastOn(accent), accent);
            assertReadable(id, kit.accentOnSurface(activity, accent), kit.surfaceColor(activity));
            kit.styleTonalAccentButton(button, accent);
            RippleDrawable ripple = (RippleDrawable) button.getBackground();
            GradientDrawable fill = (GradientDrawable) ripple.getDrawable(0).getCurrent();
            assertReadable(id, button.getCurrentTextColor(), fill.getColor().getDefaultColor());
        }
        assertEquals(Color.YELLOW, kit.readableAccent(Color.YELLOW, Color.BLACK));
        assertReadable("pink", kit.readableAccent(0xffffc0cb, Color.WHITE), Color.WHITE);
    }

    private void assertReadable(String id, int ink, int fill) {
        double a = Color.luminance(ink) + 0.05;
        double b = Color.luminance(fill) + 0.05;
        assertTrue(id, Math.max(a, b) / Math.min(a, b) >= 4.5);
    }
}
