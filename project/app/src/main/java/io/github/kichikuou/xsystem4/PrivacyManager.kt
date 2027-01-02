package io.github.kichikuou.xsystem4

import android.app.Activity
import android.app.ActivityManager
import android.app.Application
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Process
import android.os.SystemClock
import android.view.Window
import android.view.WindowManager
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.RandomAccessFile
import java.lang.ref.WeakReference
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.atomic.AtomicLong

/**
 * Persistent preferences and cryptographic helpers for mobile privacy settings:
 * - Secure Screen (FLAG_SECURE: blank Recents preview + block screenshots/screen recording)
 * - 3x3 Pattern App Lock (salted SHA-256 pattern digest)
 *
 * Stored in an atomic cross-process file under filesDir so changes made in Settings (main process)
 * take effect immediately in `:game` (`XSystem4Activity`, `ManualActivity`) without stale
 * MODE_PRIVATE SharedPreferences caches.
 */
object PrivacyPreferences {
    const val MIN_PATTERN_LENGTH = 4
    const val MAX_FAILED_ATTEMPTS = 5
    const val COOLDOWN_DURATION_MS = 30_000L

    private const val PREFS_NAME = "alicehub_privacy"
    private const val CONFIG_FILE_NAME = ".alicehub_privacy_config"
    private const val KEY_SECURE_SCREEN = "secure_screen"
    private const val KEY_APP_LOCK_ENABLED = "app_lock_enabled"
    private const val KEY_PATTERN_SALT = "pattern_salt"
    private const val KEY_PATTERN_HASH = "pattern_hash"

    private val configLock = Any()
    private val tmpSeq = AtomicLong(0L)

    private data class StoredConfig(
        val secureScreen: Boolean = false,
        val appLockEnabled: Boolean = false,
        val patternSalt: String = "",
        val patternHash: String = ""
    )

    private fun legacyPrefs(context: Context) =
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    internal fun configFile(context: Context): File =
        File(context.applicationContext.filesDir, CONFIG_FILE_NAME)

    internal fun writeAtomicPrivateFile(target: File, content: String) {
        val parent = target.parentFile ?: return
        parent.mkdirs()
        val tmp = File(
            parent,
            ".${target.name}.${Process.myPid()}.${Thread.currentThread().id}.${tmpSeq.incrementAndGet()}.tmp"
        )
        try {
            tmp.writeText(content, Charsets.UTF_8)
            tmp.setReadable(false, false)
            tmp.setReadable(true, true)
            tmp.setWritable(false, false)
            tmp.setWritable(true, true)
            if (!tmp.renameTo(target)) {
                target.writeText(content, Charsets.UTF_8)
                target.setReadable(false, false)
                target.setReadable(true, true)
                target.setWritable(false, false)
                target.setWritable(true, true)
                tmp.delete()
            }
        } catch (_: Throwable) {
            try {
                tmp.delete()
            } catch (_: Throwable) {
            }
        }
    }

    private fun readConfigLocked(context: Context): StoredConfig {
        val file = configFile(context)
        if (file.isFile) {
            try {
                val obj = JSONObject(file.readText(Charsets.UTF_8))
                return StoredConfig(
                    secureScreen = obj.optBoolean(KEY_SECURE_SCREEN, false),
                    appLockEnabled = obj.optBoolean(KEY_APP_LOCK_ENABLED, false),
                    patternSalt = obj.optString(KEY_PATTERN_SALT, ""),
                    patternHash = obj.optString(KEY_PATTERN_HASH, "")
                )
            } catch (_: Throwable) {
                return StoredConfig()
            }
        }
        // One-time migration from legacy per-process SharedPreferences.
        val p = legacyPrefs(context)
        if (p.contains(KEY_SECURE_SCREEN) || p.contains(KEY_APP_LOCK_ENABLED) ||
            p.contains(KEY_PATTERN_SALT) || p.contains(KEY_PATTERN_HASH)
        ) {
            val migrated = StoredConfig(
                secureScreen = p.getBoolean(KEY_SECURE_SCREEN, false),
                appLockEnabled = p.getBoolean(KEY_APP_LOCK_ENABLED, false),
                patternSalt = p.getString(KEY_PATTERN_SALT, "").orEmpty(),
                patternHash = p.getString(KEY_PATTERN_HASH, "").orEmpty()
            )
            writeConfigLocked(context, migrated)
            return migrated
        }
        return StoredConfig()
    }

    private fun writeConfigLocked(context: Context, cfg: StoredConfig) {
        val obj = JSONObject()
            .put(KEY_SECURE_SCREEN, cfg.secureScreen)
            .put(KEY_APP_LOCK_ENABLED, cfg.appLockEnabled)
            .put(KEY_PATTERN_SALT, cfg.patternSalt)
            .put(KEY_PATTERN_HASH, cfg.patternHash)
        writeAtomicPrivateFile(configFile(context), obj.toString())
    }

    private fun updateConfig(context: Context, transform: (StoredConfig) -> StoredConfig): StoredConfig =
        synchronized(configLock) {
            val next = transform(readConfigLocked(context))
            writeConfigLocked(context, next)
            next
        }

    fun isSecureScreenEnabled(context: Context): Boolean = synchronized(configLock) {
        readConfigLocked(context).secureScreen
    }

    fun setSecureScreenEnabled(context: Context, enabled: Boolean) {
        updateConfig(context) { it.copy(secureScreen = enabled) }
        PrivacySessionController.refreshSecureScreenOnLiveActivities(context)
    }

    fun hasPattern(context: Context): Boolean = synchronized(configLock) {
        val cfg = readConfigLocked(context)
        cfg.patternSalt.isNotEmpty() && cfg.patternHash.isNotEmpty()
    }

    fun isAppLockEnabled(context: Context): Boolean = synchronized(configLock) {
        val cfg = readConfigLocked(context)
        cfg.appLockEnabled && cfg.patternSalt.isNotEmpty() && cfg.patternHash.isNotEmpty()
    }

    fun savePatternAndEnable(context: Context, pattern: List<Int>): Boolean {
        val normalized = normalizePattern(pattern)
        if (normalized.size < MIN_PATTERN_LENGTH) return false
        val salt = generateSaltHex()
        val digest = hashPattern(normalized, salt)
        updateConfig(context) {
            it.copy(
                appLockEnabled = true,
                patternSalt = salt,
                patternHash = digest
            )
        }
        return true
    }

    fun verifyPattern(context: Context, pattern: List<Int>): Boolean {
        val cfg = synchronized(configLock) { readConfigLocked(context) }
        val salt = cfg.patternSalt
        val expected = cfg.patternHash
        if (salt.isEmpty() || expected.isEmpty()) return false
        val normalized = normalizePattern(pattern)
        if (normalized.size < MIN_PATTERN_LENGTH) return false
        val actual = hashPattern(normalized, salt)
        return constantTimeEquals(expected, actual)
    }

    fun disableAppLock(context: Context) {
        updateConfig(context) {
            it.copy(
                appLockEnabled = false,
                patternSalt = "",
                patternHash = ""
            )
        }
        legacyPrefs(context).edit()
            .putBoolean(KEY_APP_LOCK_ENABLED, false)
            .remove(KEY_PATTERN_SALT)
            .remove(KEY_PATTERN_HASH)
            .apply()
    }

    fun applySecureScreen(activity: Activity) {
        if (activity is AppLockActivity) {
            setWindowSecure(activity.window, true)
        } else {
            setWindowSecure(activity.window, isSecureScreenEnabled(activity))
        }
    }

    fun applySecureScreen(context: Context, window: Window?) {
        setWindowSecure(window, isSecureScreenEnabled(context))
    }

    fun setWindowSecure(window: Window?, secure: Boolean) {
        if (window == null) return
        if (secure) {
            window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        } else {
            window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
        }
    }

    fun formatSummary(context: Context): String {
        val secure = isSecureScreenEnabled(context)
        val lock = isAppLockEnabled(context)
        return when {
            secure && lock -> context.getString(
                R.string.privacy_summary_both,
                context.getString(R.string.privacy_secure_screen_title),
                context.getString(R.string.privacy_app_lock_title)
            )
            secure -> context.getString(R.string.privacy_secure_screen_title)
            lock -> context.getString(R.string.privacy_app_lock_title)
            else -> context.getString(R.string.privacy_status_off)
        }
    }

    /**
     * Returns the intermediate dot index between [from] and [to] on a 3x3 grid (0..8)
     * if they span straight across an unselected middle dot, or null otherwise.
     */
    fun intermediateDot(from: Int, to: Int): Int? {
        if (from !in 0..8 || to !in 0..8 || from == to) return null
        val r1 = from / 3
        val c1 = from % 3
        val r2 = to / 3
        val c2 = to % 3
        val dr = r2 - r1
        val dc = c2 - c1
        if (dr % 2 == 0 && dc % 2 == 0) {
            val midR = (r1 + r2) / 2
            val midC = (c1 + c2) / 2
            val mid = midR * 3 + midC
            if (mid != from && mid != to) return mid
        }
        return null
    }

    fun normalizePattern(dots: List<Int>): List<Int> {
        val out = ArrayList<Int>(dots.size)
        for (dot in dots) {
            if (dot !in 0..8 || out.contains(dot)) continue
            if (out.isNotEmpty()) {
                val mid = intermediateDot(out.last(), dot)
                if (mid != null && !out.contains(mid)) {
                    out.add(mid)
                }
            }
            out.add(dot)
        }
        return out
    }

    internal fun hashPattern(dots: List<Int>, saltHex: String): String {
        val payload = "$saltHex:${dots.joinToString("-")}"
        val md = MessageDigest.getInstance("SHA-256")
        val bytes = md.digest(payload.toByteArray(Charsets.UTF_8))
        return bytesToHex(bytes)
    }

    private fun generateSaltHex(): String {
        val bytes = ByteArray(16)
        SecureRandom().nextBytes(bytes)
        return bytesToHex(bytes)
    }

    private fun bytesToHex(bytes: ByteArray): String {
        val hex = CharArray(bytes.size * 2)
        val digits = "0123456789abcdef"
        for (i in bytes.indices) {
            val v = bytes[i].toInt() and 0xFF
            hex[i * 2] = digits[v ushr 4]
            hex[i * 2 + 1] = digits[v and 0x0F]
        }
        return String(hex)
    }

    private fun constantTimeEquals(a: String, b: String): Boolean {
        if (a.length != b.length) return false
        var diff = 0
        for (i in a.indices) {
            diff = diff or (a[i].code xor b[i].code)
        }
        return diff == 0
    }
}

/**
 * Tracks application foreground/background transitions and live Activity windows across both the
 * main process and `:game` (`XSystem4Activity`, `ManualActivity`) to enforce FLAG_SECURE and
 * trigger 3x3 pattern App Lock on cold launch and return from background without re-locking or
 * looping across process hops.
 */
object PrivacySessionController {
    private const val SESSION_FILE_NAME = ".alicehub_privacy_session"
    private const val SESSION_LOCK_FILE_NAME = ".alicehub_privacy_session.lock"
    private const val HANDOFF_GRACE_MS = 2_000L

    private val sessionLock = Any()
    private val liveActivities = ArrayList<WeakReference<Activity>>()
    private var appContext: Context? = null
    private var installedAppRef: WeakReference<Application>? = null
    private var startedCount = 0
    private var configChangeInProgress = false
    private var failedAttempts = 0
    private var cooldownUntilElapsedMs = 0L

    // Injectable seams for deterministic multi-process unit testing.
    internal var processIdProvider: () -> Int = { Process.myPid() }
    internal var elapsedRealtimeProvider: () -> Long = { SystemClock.elapsedRealtime() }
    internal var liveProcessIdsProvider: (Context) -> Set<Int>? = { ctx -> queryLiveAppPids(ctx) }

    private data class SessionState(
        var unlocked: Boolean = false,
        var unlockedElapsedMs: Long = 0L,
        var handoffUntilElapsedMs: Long = 0L,
        val activePids: MutableSet<Int> = LinkedHashSet()
    )

    private fun queryLiveAppPids(context: Context): Set<Int>? {
        return try {
            val am = context.applicationContext.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager
                ?: return null
            val procs = am.runningAppProcesses
            if (procs.isNullOrEmpty()) null else procs.map { it.pid }.toSet()
        } catch (_: Throwable) {
            null
        }
    }

    private fun isPidAlive(pid: Int, livePids: Set<Int>?): Boolean {
        if (pid <= 0) return false
        if (pid == processIdProvider()) return true
        if (livePids != null) return pid in livePids
        return File("/proc/$pid").exists()
    }

    private fun sessionFile(context: Context): File =
        File(context.applicationContext.filesDir, SESSION_FILE_NAME)

    private fun sessionLockFile(context: Context): File =
        File(context.applicationContext.filesDir, SESSION_LOCK_FILE_NAME)

    private fun <T> withCrossProcessSessionLock(context: Context, block: () -> T): T = synchronized(sessionLock) {
        val lockFile = sessionLockFile(context)
        lockFile.parentFile?.mkdirs()
        try {
            RandomAccessFile(lockFile, "rw").use { raf ->
                val lock = raf.channel.lock()
                try {
                    block()
                } finally {
                    try {
                        lock.release()
                    } catch (_: Throwable) {
                    }
                }
            }
        } catch (_: Throwable) {
            block()
        }
    }

    private fun readSessionLocked(context: Context, nowElapsed: Long): SessionState {
        val file = sessionFile(context)
        if (!file.isFile) return SessionState()
        val state = try {
            val obj = JSONObject(file.readText(Charsets.UTF_8))
            val pids = LinkedHashSet<Int>()
            val arr = obj.optJSONArray("active_pids")
            if (arr != null) {
                for (i in 0 until arr.length()) {
                    val p = arr.optInt(i, -1)
                    if (p > 0) pids.add(p)
                }
            }
            SessionState(
                unlocked = obj.optBoolean("unlocked", false),
                unlockedElapsedMs = obj.optLong("unlocked_elapsed_ms", 0L),
                handoffUntilElapsedMs = obj.optLong("handoff_until_elapsed_ms", 0L),
                activePids = pids
            )
        } catch (_: Throwable) {
            return SessionState()
        }

        val livePids = liveProcessIdsProvider(context)
        state.activePids.removeAll { !isPidAlive(it, livePids) }

        if (state.unlocked) {
            val rebooted = state.unlockedElapsedMs > nowElapsed
            val orphaned = state.activePids.isEmpty() && nowElapsed >= state.handoffUntilElapsedMs
            if (rebooted || orphaned) {
                state.unlocked = false
                state.handoffUntilElapsedMs = 0L
            }
        }
        return state
    }

    private fun writeSessionLocked(context: Context, state: SessionState) {
        val arr = JSONArray()
        for (pid in state.activePids) {
            arr.put(pid)
        }
        val obj = JSONObject()
            .put("unlocked", state.unlocked)
            .put("unlocked_elapsed_ms", state.unlockedElapsedMs)
            .put("handoff_until_elapsed_ms", state.handoffUntilElapsedMs)
            .put("active_pids", arr)
        PrivacyPreferences.writeAtomicPrivateFile(sessionFile(context), obj.toString())
    }

    private fun resolveContext(context: Context?): Context? {
        val resolved = context?.applicationContext ?: appContext
        if (resolved != null) appContext = resolved
        return resolved
    }

    internal fun onProcessForegroundChanged(context: Context, isForeground: Boolean) {
        val ctx = resolveContext(context) ?: return
        val myPid = processIdProvider()
        val now = elapsedRealtimeProvider()
        withCrossProcessSessionLock(ctx) {
            val state = readSessionLocked(ctx, now)
            if (isForeground) {
                state.activePids.add(myPid)
                state.handoffUntilElapsedMs = 0L
            } else {
                state.activePids.remove(myPid)
                if (state.activePids.isEmpty() &&
                    now >= state.handoffUntilElapsedMs &&
                    PrivacyPreferences.isAppLockEnabled(ctx)
                ) {
                    state.unlocked = false
                }
            }
            writeSessionLocked(ctx, state)
        }
    }

    /**
     * Records a brief grace window when an already-unlocked process launches an Activity in
     * another process (e.g. `main` -> `:game`), preventing a premature re-lock if the source
     * Activity's `onStop()` races slightly ahead of the destination process's `onStart()`.
     */
    fun markProcessHandoff(context: Context) {
        val ctx = resolveContext(context) ?: return
        val now = elapsedRealtimeProvider()
        withCrossProcessSessionLock(ctx) {
            val state = readSessionLocked(ctx, now)
            if (state.unlocked) {
                state.handoffUntilElapsedMs = maxOf(state.handoffUntilElapsedMs, now + HANDOFF_GRACE_MS)
                writeSessionLocked(ctx, state)
            }
        }
    }

    fun install(app: Application) {
        appContext = app.applicationContext
        if (installedAppRef?.get() === app) return
        installedAppRef = WeakReference(app)
        app.registerActivityLifecycleCallbacks(object : Application.ActivityLifecycleCallbacks {
            override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) {
                appContext = activity.applicationContext
                trackActivity(activity)
                PrivacyPreferences.applySecureScreen(activity)
            }

            override fun onActivityStarted(activity: Activity) {
                appContext = activity.applicationContext
                if (activity is System4RenderActivity) return
                val wasBackground = startedCount == 0
                if (!configChangeInProgress) {
                    startedCount += 1
                }
                configChangeInProgress = false
                if (wasBackground && startedCount > 0) {
                    onProcessForegroundChanged(activity, true)
                }
            }

            override fun onActivityResumed(activity: Activity) {
                appContext = activity.applicationContext
                PrivacyPreferences.applySecureScreen(activity)
                if (shouldLaunchLockScreen(activity)) {
                    val intent = Intent(activity, AppLockActivity::class.java).apply {
                        addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    }
                    activity.startActivity(intent)
                    @Suppress("DEPRECATION")
                    activity.overridePendingTransition(0, 0)
                }
            }

            override fun onActivityPaused(activity: Activity) {}

            override fun onActivityStopped(activity: Activity) {
                if (activity is System4RenderActivity) return
                configChangeInProgress = activity.isChangingConfigurations
                if (!configChangeInProgress) {
                    startedCount = (startedCount - 1).coerceAtLeast(0)
                    if (startedCount == 0) {
                        onProcessForegroundChanged(activity, false)
                    }
                }
            }

            override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) {}

            override fun onActivityDestroyed(activity: Activity) {
                untrackActivity(activity)
            }
        })
    }

    fun shouldLaunchLockScreen(activity: Activity): Boolean {
        if (activity is AppLockActivity || activity is System4RenderActivity) return false
        return isLocked(activity)
    }

    @JvmOverloads
    fun markUnlocked(context: Context? = null) {
        failedAttempts = 0
        cooldownUntilElapsedMs = 0L
        val ctx = resolveContext(context) ?: return
        val myPid = processIdProvider()
        val now = elapsedRealtimeProvider()
        withCrossProcessSessionLock(ctx) {
            val state = readSessionLocked(ctx, now)
            state.unlocked = true
            state.unlockedElapsedMs = now
            state.handoffUntilElapsedMs = now + HANDOFF_GRACE_MS
            if (startedCount > 0) {
                state.activePids.add(myPid)
            }
            writeSessionLocked(ctx, state)
        }
    }

    @JvmOverloads
    fun markLocked(context: Context? = null) {
        val ctx = resolveContext(context) ?: return
        val now = elapsedRealtimeProvider()
        withCrossProcessSessionLock(ctx) {
            val state = readSessionLocked(ctx, now)
            state.unlocked = false
            state.handoffUntilElapsedMs = 0L
            writeSessionLocked(ctx, state)
        }
    }

    fun isLocked(context: Context): Boolean {
        val ctx = resolveContext(context) ?: context
        if (!PrivacyPreferences.isAppLockEnabled(ctx)) return false
        val now = elapsedRealtimeProvider()
        return withCrossProcessSessionLock(ctx) {
            !readSessionLocked(ctx, now).unlocked
        }
    }

    fun remainingCooldownSeconds(): Int {
        val remaining = cooldownUntilElapsedMs - elapsedRealtimeProvider()
        if (remaining <= 0L) return 0
        return ((remaining + 999L) / 1000L).toInt()
    }

    fun recordFailedAttempt(): Int {
        failedAttempts += 1
        if (failedAttempts >= PrivacyPreferences.MAX_FAILED_ATTEMPTS) {
            cooldownUntilElapsedMs = elapsedRealtimeProvider() + PrivacyPreferences.COOLDOWN_DURATION_MS
            failedAttempts = 0
        }
        return remainingCooldownSeconds()
    }

    fun refreshSecureScreenOnLiveActivities(context: Context) {
        val secure = PrivacyPreferences.isSecureScreenEnabled(context)
        val iterator = liveActivities.iterator()
        while (iterator.hasNext()) {
            val act = iterator.next().get()
            if (act == null || act.isDestroyed) {
                iterator.remove()
                continue
            }
            if (act is AppLockActivity) {
                PrivacyPreferences.setWindowSecure(act.window, true)
            } else {
                PrivacyPreferences.setWindowSecure(act.window, secure)
            }
        }
    }

    private fun trackActivity(activity: Activity) {
        liveActivities.removeAll { it.get() == null || it.get() === activity }
        liveActivities.add(WeakReference(activity))
    }

    private fun untrackActivity(activity: Activity) {
        liveActivities.removeAll { it.get() == null || it.get() === activity }
    }

    @JvmOverloads
    fun resetForTesting(context: Context? = null) {
        liveActivities.clear()
        startedCount = 0
        configChangeInProgress = false
        failedAttempts = 0
        cooldownUntilElapsedMs = 0L
        processIdProvider = { Process.myPid() }
        elapsedRealtimeProvider = { SystemClock.elapsedRealtime() }
        liveProcessIdsProvider = { ctx -> queryLiveAppPids(ctx) }
        val ctx = resolveContext(context)
        if (ctx != null) {
            sessionFile(ctx).delete()
        }
    }
}

class AliceHubApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        NativeSyncClient.knownHostsFile = File(filesDir, "sync_known_hosts")
        PrivacySessionController.install(this)
    }
}
