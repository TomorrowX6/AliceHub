package io.github.kichikuou.xsystem4;

import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.Shadows;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;

import java.io.File;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class AiTranslateTargetLanguageTest {
    @Test
    public void defaultTargetFollowsCurrentAppLanguage() {
        Context context = RuntimeEnvironment.getApplication();
        File configFile = new File(context.getFilesDir(), "ai_translate_config.json");
        if (configFile.exists()) assertTrue(configFile.delete());

        AppSettings.INSTANCE.setLanguageMode(context, AppSettings.LANG_EN);
        assertEquals("English", AiTranslateConfig.INSTANCE.defaultTargetLanguage(context));
        assertEquals("English", AiTranslateConfig.INSTANCE.load(context).getTargetLanguage());

        AppSettings.INSTANCE.setLanguageMode(context, AppSettings.LANG_JA);
        assertEquals("日本語", AiTranslateConfig.INSTANCE.defaultTargetLanguage(context));
        assertEquals("日本語", AiTranslateConfig.INSTANCE.load(context).getTargetLanguage());

        AppSettings.INSTANCE.setLanguageMode(context, AppSettings.LANG_ZH);
        assertEquals("简体中文", AiTranslateConfig.INSTANCE.defaultTargetLanguage(context));
        assertEquals("简体中文", AiTranslateConfig.INSTANCE.load(context).getTargetLanguage());
    }

    @Test
    public void customTargetLanguageCanBeEnteredAndSaved() {
        Context context = RuntimeEnvironment.getApplication();
        File configFile = new File(context.getFilesDir(), "ai_translate_config.json");
        if (configFile.exists()) assertTrue(configFile.delete());
        AppSettings.INSTANCE.setLanguageMode(context, AppSettings.LANG_EN);

        Intent intent = new Intent(context, AiTranslateSettingsActivity.class);
        intent.putExtra(AiTranslateSettingsActivity.EXTRA_GAME_ID, GameCatalog.ID_RANCE10);
        intent.putExtra(AiTranslateSettingsActivity.EXTRA_GAME_KEY, "AiTargetLanguageTest");
        ActivityController<AiTranslateSettingsActivity> controller =
                Robolectric.buildActivity(AiTranslateSettingsActivity.class, intent).create().resume();
        AiTranslateSettingsActivity activity = controller.get();
        Button targetButton = activity.findViewById(R.id.btn_ai_target_lang);
        assertEquals("English", targetButton.getText().toString());

        targetButton.performClick();
        AlertDialog picker = org.robolectric.shadows.ShadowAlertDialog.getLatestAlertDialog();
        int customIndex = AiTranslateConfig.INSTANCE.getTARGET_LANGUAGE_OPTIONS().size();
        Shadows.shadowOf(picker).clickOnItem(customIndex);
        Shadows.shadowOf(Looper.getMainLooper()).idle();

        AlertDialog inputDialog = org.robolectric.shadows.ShadowAlertDialog.getLatestAlertDialog();
        assertNotNull(inputDialog);
        EditText input = findEditText(inputDialog.getWindow().getDecorView());
        assertNotNull(input);
        input.setText("Français");
        inputDialog.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        Shadows.shadowOf(Looper.getMainLooper()).idle();
        assertEquals("Français", targetButton.getText().toString());

        activity.findViewById(R.id.btn_ai_save).performClick();
        assertEquals("Français", AiTranslateConfig.INSTANCE.load(context).getTargetLanguage());
    }

    private static EditText findEditText(View root) {
        if (root instanceof EditText) return (EditText) root;
        if (root instanceof ViewGroup) {
            ViewGroup group = (ViewGroup) root;
            for (int i = 0; i < group.getChildCount(); i++) {
                EditText found = findEditText(group.getChildAt(i));
                if (found != null) return found;
            }
        }
        return null;
    }
}
