package io.github.kichikuou.xsystem4

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.Locale

/**
 * Per-game, per-font overrides of the font size, the letter spacing and the text
 * overflow guard.
 *
 * A font is identified by the MD5 of its file contents, not by its file name:
 * two files with the same name but different content are different fonts, and a
 * renamed file keeps its settings. The system default font uses the id
 * [DEFAULT_FONT_ID].
 *
 * A missing field means "inherit the per-game value" (font size falls back to the
 * existing per-game font scale, letter spacing to its per-game value, the overflow
 * guard defaults to on).
 */
object FontAdjustments {
    private const val PREFS_NAME = "alicehub_font_adjustments"
    private const val KEY_ENTRIES = "entries_v1"
    const val DEFAULT_FONT_ID = "default"
    private const val KEY_FONT_SIZE = "font_size"
    private const val KEY_LETTER_SPACING = "letter_spacing"
    private const val KEY_LINE_SPACING = "line_spacing"
    const val DEFAULT_LINE_SPACING_PCT = 100
    const val MIN_LINE_SPACING_PCT = 50
    const val MAX_LINE_SPACING_PCT = 200

    private const val KEY_OVERFLOW_GUARD = "overflow_guard"

    data class Values(
        val fontSizePercent: Int? = null,
        val letterSpacingPercent: Int? = null,
        val lineSpacingPercent: Int? = null,
        val overflowGuard: Boolean? = null,
    )

    private val md5Cache = HashMap<String, Triple<Long, Long, String>>()

    fun md5(file: File): String? {
        if (!file.isFile) return null
        val length = file.length()
        val modified = file.lastModified()
        synchronized(md5Cache) {
            md5Cache[file.absolutePath]?.let { (cachedLength, cachedModified, value) ->
                if (cachedLength == length && cachedModified == modified) return value
            }
        }
        val digest = try {
            MessageDigest.getInstance("MD5")
        } catch (_: Throwable) {
            return null
        }
        try {
            file.inputStream().use { input ->
                val buffer = ByteArray(64 * 1024)
                while (true) {
                    val n = input.read(buffer)
                    if (n < 0) break
                    digest.update(buffer, 0, n)
                }
            }
        } catch (_: Throwable) {
            return null
        }
        val hex = digest.digest().joinToString("") { String.format(Locale.ROOT, "%02x", it) }
        synchronized(md5Cache) {
            md5Cache[file.absolutePath] = Triple(length, modified, hex)
        }
        return hex
    }

    /** MD5 of the font selected for this game, or [DEFAULT_FONT_ID] for the system default font. */
    fun fontId(context: Context, gameKey: String?): String {
        val key = GameModifierBridge.normalizeUiScaleGameKey(gameKey) ?: return DEFAULT_FONT_ID
        return GameFontSettings.resolveFont(context, key)?.let(::md5) ?: DEFAULT_FONT_ID
    }

    private fun prefs(context: Context) =
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    @Synchronized
    private fun readEntries(context: Context): JSONObject {
        val raw = prefs(context).getString(KEY_ENTRIES, null) ?: return JSONObject()
        return try {
            JSONObject(raw)
        } catch (_: Throwable) {
            JSONObject()
        }
    }

    @Synchronized
    private fun writeEntries(context: Context, entries: JSONObject) {
        prefs(context).edit().putString(KEY_ENTRIES, entries.toString()).apply()
    }

    private fun entryKey(gameKey: String, fontId: String): String = gameKey + "\u001f" + fontId

    fun getValues(context: Context, gameKey: String?): Values {
        val key = GameModifierBridge.normalizeUiScaleGameKey(gameKey) ?: return Values()
        val fontId = fontId(context, key)
        val entry = readEntries(context).optJSONObject(entryKey(key, fontId)) ?: return Values()
        return Values(
            fontSizePercent = if (entry.has(KEY_FONT_SIZE)) entry.optInt(KEY_FONT_SIZE) else null,
            letterSpacingPercent = if (entry.has(KEY_LETTER_SPACING)) entry.optInt(KEY_LETTER_SPACING) else null,
            lineSpacingPercent = if (entry.has(KEY_LINE_SPACING)) entry.optInt(KEY_LINE_SPACING) else null,
            overflowGuard = if (entry.has(KEY_OVERFLOW_GUARD)) entry.optBoolean(KEY_OVERFLOW_GUARD) else null,
        )
    }

    private fun updateEntry(context: Context, gameKey: String?, update: (JSONObject) -> Unit) {
        val key = GameModifierBridge.normalizeUiScaleGameKey(gameKey) ?: return
        val fontId = fontId(context, key)
        val entries = readEntries(context)
        val name = entryKey(key, fontId)
        val entry = entries.optJSONObject(name) ?: JSONObject()
        update(entry)
        if (entry.length() == 0) entries.remove(name) else entries.put(name, entry)
        writeEntries(context, entries)
    }

    fun setFontSizePercent(context: Context, gameKey: String?, pct: Int) {
        val clamped = GameModifierBridge.clampFontScale(pct)
        updateEntry(context, gameKey) { it.put(KEY_FONT_SIZE, clamped) }
    }

    fun setLetterSpacingPercent(context: Context, gameKey: String?, pct: Int) {
        val clamped = GameModifierBridge.clampLetterSpacing(pct)
        updateEntry(context, gameKey) { it.put(KEY_LETTER_SPACING, clamped) }
    }

    fun clampLineSpacing(pct: Int): Int = pct.coerceIn(MIN_LINE_SPACING_PCT, MAX_LINE_SPACING_PCT)

    fun setLineSpacingPercent(context: Context, gameKey: String?, pct: Int) {
        val clamped = clampLineSpacing(pct)
        updateEntry(context, gameKey) { it.put(KEY_LINE_SPACING, clamped) }
    }

    fun effectiveLineSpacingPercent(context: Context, gameKey: String?): Int {
        val key = GameModifierBridge.normalizeUiScaleGameKey(gameKey) ?: return DEFAULT_LINE_SPACING_PCT
        return getValues(context, key).lineSpacingPercent ?: DEFAULT_LINE_SPACING_PCT
    }

    fun setOverflowGuard(context: Context, gameKey: String?, enabled: Boolean) {        updateEntry(context, gameKey) { it.put(KEY_OVERFLOW_GUARD, enabled) }
    }

    /** Removes every override of the font currently selected for this game. */
    fun reset(context: Context, gameKey: String?) {
        val key = GameModifierBridge.normalizeUiScaleGameKey(gameKey) ?: return
        val fontId = fontId(context, key)
        val entries = readEntries(context)
        entries.remove(entryKey(key, fontId))
        writeEntries(context, entries)
        // Older builds (and the in-game modifier dialog) store the font size / letter
        // spacing per game instead of per font. Clear those too, otherwise the fallback
        // keeps the old font size and "Reset Settings" would appear to do nothing.
        GameModifierBridge.setFontScalePercent(context, key, GameModifierBridge.DEFAULT_FONT_SCALE_PCT)
        GameModifierBridge.setLetterSpacingPercent(context, key, GameModifierBridge.DEFAULT_LETTER_SPACING_PCT)
    }

    fun effectiveFontSizePercent(context: Context, gameKey: String?): Int {
        val key = GameModifierBridge.normalizeUiScaleGameKey(gameKey) ?: return GameModifierBridge.DEFAULT_FONT_SCALE_PCT
        return getValues(context, key).fontSizePercent
            ?: GameModifierBridge.getFontScalePercent(context, key)
    }

    fun effectiveLetterSpacingPercent(context: Context, gameKey: String?): Int {
        val key = GameModifierBridge.normalizeUiScaleGameKey(gameKey) ?: return GameModifierBridge.DEFAULT_LETTER_SPACING_PCT
        return getValues(context, key).letterSpacingPercent
            ?: GameModifierBridge.getLetterSpacingPercent(context, key)
    }

    fun effectiveOverflowGuard(context: Context, gameKey: String?): Boolean {
        val key = GameModifierBridge.normalizeUiScaleGameKey(gameKey) ?: return true
        return getValues(context, key).overflowGuard ?: true
    }
}
