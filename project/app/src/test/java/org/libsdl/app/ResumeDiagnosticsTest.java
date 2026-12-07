package org.libsdl.app;

import android.app.Activity;
import android.util.Log;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowLog;
import static org.junit.Assert.*;

/** Snapshot hooks must not enter JNI or change the lifecycle state they observe. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class ResumeDiagnosticsTest {
    private static final String TAG = "AliceHubResume";

    @Before public void reset() {
        SDLActivity.initialize();
        ShadowLog.clear();
    }

    @Test public void traceIsOffByDefaultPriority() {
        ShadowLog.setLoggable(TAG, Log.INFO);
        SDLActivity.traceResumeState("disabled");
        assertTrue(ShadowLog.getLogsForTag(TAG).isEmpty());
        assertEquals(SDLActivity.NativeState.INIT, SDLActivity.mCurrentNativeState);
    }

    @Test public void pendingResumeIsObservedWithoutExecutingIt() {
        ShadowLog.setLoggable(TAG, Log.DEBUG);
        SDLActivity.mCurrentNativeState = SDLActivity.NativeState.PAUSED;
        SDLActivity.mNextNativeState = SDLActivity.NativeState.RESUMED;
        SDLActivity.mIsResumedCalled = true;
        SDLActivity.mHasFocus = false;
        // No SDL libraries or native thread are loaded/started in this test.
        SDLActivity.traceResumeState("test.pending");
        assertEquals(1, ShadowLog.getLogsForTag(TAG).size());
        String text = ShadowLog.getLogsForTag(TAG).get(0).msg;
        assertTrue(text.contains("current=PAUSED next=RESUMED"));
        assertTrue(text.contains("resumed=true focus=false ready=false surfaceValid=false thread=none"));
        assertEquals(SDLActivity.NativeState.PAUSED, SDLActivity.mCurrentNativeState);
        assertEquals(SDLActivity.NativeState.RESUMED, SDLActivity.mNextNativeState);
        assertNull(SDLActivity.mSDLThread);
    }

    @Test public void setWindowStyleOnMainThreadDoesNotSelfDeadlock() {
        SDLActivity activity = Robolectric.buildActivity(SDLActivity.class).get();
        activity.setTheme(android.R.style.Theme_NoTitleBar);
        SDL.setContext(activity);
        SDLActivity.mSingleton = activity;
        SDLActivity.mSurface = new SDLSurface(activity);
        SDLActivity.mFullscreenModeActive = false;

        long startMs = System.currentTimeMillis();
        SDLActivity.setWindowStyle(true);
        long elapsedMs = System.currentTimeMillis() - startMs;

        assertTrue("setWindowStyle(true) on UI thread stalled for " + elapsedMs + "ms", elapsedMs < 250L);
        assertTrue(SDLActivity.mFullscreenModeActive);
    }

    public static class LifecycleTestActivity extends SDLActivity {
        boolean fakeMultiWindow = false;
        int pauseCalls = 0;
        int resumeCalls = 0;

        @Override
        protected boolean isActivityInMultiWindowMode() {
            return fakeMultiWindow;
        }

        @Override
        protected void pauseNativeThread() {
            pauseCalls++;
            mNextNativeState = NativeState.PAUSED;
            mIsResumedCalled = false;
        }

        @Override
        protected void resumeNativeThread() {
            resumeCalls++;
            mNextNativeState = NativeState.RESUMED;
            mIsResumedCalled = true;
        }
    }

    @Test public void fullscreenPausePausesNativeThreadImmediatelyBeforeStop() {
        LifecycleTestActivity activity = Robolectric.buildActivity(LifecycleTestActivity.class).get();
        activity.fakeMultiWindow = false;
        SDLActivity.mIsResumedCalled = true;

        activity.onPause();
        assertEquals(1, activity.pauseCalls);
        assertFalse(SDLActivity.mIsResumedCalled);
        assertEquals(SDLActivity.NativeState.PAUSED, SDLActivity.mNextNativeState);

        activity.onStart();
        assertEquals(0, activity.resumeCalls);
        activity.onResume();
        assertEquals(1, activity.resumeCalls);
        assertTrue(SDLActivity.mIsResumedCalled);
        assertEquals(SDLActivity.NativeState.RESUMED, SDLActivity.mNextNativeState);
    }

    @Test public void multiWindowKeepsRunningInOnPauseAndPausesInOnStop() {
        LifecycleTestActivity activity = Robolectric.buildActivity(LifecycleTestActivity.class).get();
        activity.fakeMultiWindow = true;
        SDLActivity.mIsResumedCalled = true;

        activity.onStart();
        assertEquals(1, activity.resumeCalls);
        activity.onPause();
        assertEquals(0, activity.pauseCalls);
        assertTrue(SDLActivity.mIsResumedCalled);

        activity.onStop();
        assertEquals(1, activity.pauseCalls);
        assertFalse(SDLActivity.mIsResumedCalled);

        activity.onStart();
        assertEquals(2, activity.resumeCalls);
        assertTrue(SDLActivity.mIsResumedCalled);
    }

    @Test public void enteringMultiWindowWhileStartedResumesPausedNativeThread() {
        LifecycleTestActivity activity = Robolectric.buildActivity(LifecycleTestActivity.class).get();
        activity.fakeMultiWindow = false;
        SDLActivity.mIsResumedCalled = true;

        activity.onStart();
        activity.onPause();
        assertEquals(1, activity.pauseCalls);
        assertFalse(SDLActivity.mIsResumedCalled);

        activity.fakeMultiWindow = true;
        activity.onMultiWindowModeChanged(true);
        assertEquals(1, activity.resumeCalls);
        assertTrue(SDLActivity.mIsResumedCalled);
    }

    @Test public void ensureNativeSurfaceAttachedIsSafeWhenNotReadyOrBroken() {
        SDLActivity activity = Robolectric.buildActivity(SDLActivity.class).get();
        SDLSurface surface = new SDLSurface(activity);
        SDLActivity.mBrokenLibraries = true;
        surface.mIsSurfaceReady = false;
        surface.ensureNativeSurfaceAttached();
        surface.mIsSurfaceReady = true;
        surface.ensureNativeSurfaceAttached();
        SDLActivity.mBrokenLibraries = false;
        SDLActivity.mSDLThread = null;
        surface.ensureNativeSurfaceAttached();
    }
}
