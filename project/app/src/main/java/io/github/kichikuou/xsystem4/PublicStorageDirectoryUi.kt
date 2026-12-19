package io.github.kichikuou.xsystem4

import android.app.Activity
import android.app.AlertDialog
import android.net.Uri
import android.text.SpannableString
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.widget.Toast
import java.io.File

/**
 * Shared public-storage-directory editor used by both onboarding and Settings.
 * The caller owns permission/busy-state checks and the post-apply refresh action.
 */
internal object PublicStorageDirectoryUi {
    const val REQUEST_CODE = 42

    fun showOptions(
        activity: Activity,
        onTrackDialog: (AlertDialog) -> Unit,
        onApplied: () -> Unit
    ) {
        if (activity.isFinishing || activity.isDestroyed) return
        val options = mutableListOf(
            activity.getString(R.string.link_path_opt_pick_folder),
            activity.getString(R.string.link_path_opt_manual_input)
        )
        if (!AppStorage.isUsingDefaultSharedStorageDirectory(activity)) {
            options.add(activity.getString(R.string.public_storage_directory_restore_default))
        }
        onTrackDialog(AlertDialog.Builder(activity)
            .setTitle(R.string.settings_public_storage_directory)
            .setItems(options.toTypedArray()) { _, which ->
                when (which) {
                    0 -> launchFolderPicker(activity, onTrackDialog, onApplied)
                    1 -> showManualPathInput(activity, onTrackDialog, onApplied)
                    else -> applyDirectory(activity, AppStorage.defaultSharedStorageDirectory(), onApplied)
                }
            }
            .setNegativeButton(R.string.cancel, null)
            .show())
    }

    private fun launchFolderPicker(
        activity: Activity,
        onTrackDialog: (AlertDialog) -> Unit,
        onApplied: () -> Unit
    ) {
        if (!FolderPickerLauncher.launch(activity, REQUEST_CODE)) {
            showManualPathInput(activity, onTrackDialog, onApplied)
        }
    }

    private fun showManualPathInput(
        activity: Activity,
        onTrackDialog: (AlertDialog) -> Unit,
        onApplied: () -> Unit
    ) {
        LinkedPathUi.showManualPathInputDialog(
            activity = activity,
            initialPath = AppStorage.sharedStoragePath(activity),
            onPathConfirmed = { directory ->
                confirmManualPath(activity, directory, onTrackDialog, onApplied)
            },
            onTrackDialog = onTrackDialog,
            titleRes = R.string.public_storage_directory_manual_title,
            hintRes = R.string.public_storage_directory_manual_hint,
            placeholderRes = R.string.public_storage_directory_manual_placeholder,
            invalidMessageRes = R.string.public_storage_directory_manual_invalid,
            appendAliceHubButton = true,
            readClipboardButton = true
        )
    }

    private fun confirmManualPath(
        activity: Activity,
        directory: File,
        onTrackDialog: (AlertDialog) -> Unit,
        onApplied: () -> Unit
    ) {
        val checkDirectory = manualPathCheckDirectory(directory)
        val missing = checkDirectory?.let(::firstMissingFolder)
        if (missing != null) {
            onTrackDialog(AlertDialog.Builder(activity)
                .setTitle(R.string.settings_public_storage_directory)
                .setMessage(missingFolderMessage(activity, missing.first, missing.second))
                .setPositiveButton(R.string.public_storage_directory_continue) { _, _ ->
                    applyDirectory(activity, directory, onApplied)
                }
                .setNegativeButton(R.string.cancel, null)
                .show())
            return
        }
        applyDirectory(activity, directory, onApplied)
    }

    fun manualPathCheckDirectory(directory: File): File? {
        val path = directory.toPath().normalize()
        val endsWithAliceHub = path.fileName?.toString()?.equals("AliceHub", ignoreCase = true) == true
        return if (endsWithAliceHub) path.parent?.toFile() else path.toFile()
    }

    private fun firstMissingFolder(directory: File): Pair<String, File>? {
        val target = directory.toPath().normalize().toFile()
        var existing = target
        while (!existing.exists()) {
            val parent = existing.parentFile ?: return null
            if (parent == existing) return null
            existing = parent
        }
        if (existing.toPath().normalize() == target.toPath().normalize()) return null
        val relative = existing.toPath().normalize().relativize(target.toPath().normalize())
        val missingName = relative.getName(0)?.toString() ?: return null
        return missingName to existing
    }

    private fun missingFolderMessage(
        activity: Activity,
        missingName: String,
        existingParent: File
    ): CharSequence {
        val existingPath = existingParent.absolutePath
        val text = activity.getString(
            R.string.public_storage_directory_missing_folder,
            missingName,
            existingPath
        )
        val spanned = SpannableString(text)
        val accent = UiKit.primaryColor(activity)
        val missingStart = text.indexOf(missingName)
        if (missingStart >= 0) {
            spanned.setSpan(
                ForegroundColorSpan(accent),
                missingStart,
                missingStart + missingName.length,
                Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
            )
        }
        val parentStart = text.lastIndexOf(existingPath)
        if (parentStart >= 0) {
            spanned.setSpan(
                ForegroundColorSpan(accent),
                parentStart,
                parentStart + existingPath.length,
                Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
            )
        }
        return spanned
    }

    fun handlePickedTreeUri(
        activity: Activity,
        uri: Uri,
        onTrackDialog: (AlertDialog) -> Unit,
        onApplied: () -> Unit
    ) {
        val dir = LinkedGameStorage.resolveTreeUriToFile(activity, uri)
        if (dir == null) {
            onTrackDialog(AlertDialog.Builder(activity)
                .setTitle(R.string.settings_public_storage_directory)
                .setMessage(R.string.public_storage_directory_uri_unresolvable)
                .setPositiveButton(R.string.link_path_opt_manual_input) { _, _ ->
                    showManualPathInput(activity, onTrackDialog, onApplied)
                }
                .setNegativeButton(R.string.cancel, null)
                .show())
            return
        }
        showModeDialog(activity, dir, onTrackDialog, onApplied)
    }

    private fun showModeDialog(
        activity: Activity,
        selectedDir: File,
        onTrackDialog: (AlertDialog) -> Unit,
        onApplied: () -> Unit
    ) {
        val options = arrayOf(
            activity.getString(R.string.public_storage_directory_use_selected),
            activity.getString(R.string.public_storage_directory_use_child)
        )
        onTrackDialog(AlertDialog.Builder(activity)
            .setTitle(R.string.public_storage_directory_mode_title)
            .setItems(options) { _, which ->
                val candidate = if (which == 0) selectedDir else File(selectedDir, "AliceHub")
                applyDirectory(activity, candidate, onApplied)
            }
            .setNegativeButton(R.string.cancel, null)
            .show())
    }

    private fun applyDirectory(activity: Activity, directory: File, onApplied: () -> Unit) {
        if (activity.isFinishing || activity.isDestroyed) return
        if (!AppStorage.hasPermission(activity)) {
            Toast.makeText(activity, R.string.public_storage_directory_enable_first, Toast.LENGTH_SHORT).show()
            return
        }
        val candidate = directory.toPath().normalize().toFile()
        val defaultDir = AppStorage.defaultSharedStorageDirectory().toPath().normalize()
        val isDefault = candidate == defaultDir
        if (!isDefault) {
            if (candidate.toPath().nameCount <= 1) {
                invalidDirectory(activity)
                return
            }
            val mountedRoots = LinkedGameStorage.listMountedStorageRoots(activity).map {
                it.root.toPath().normalize()
            }
            val candidatePath = candidate.toPath()
            val insideMountedRoot = mountedRoots.any { root ->
                candidatePath != root && candidatePath.startsWith(root)
            }
            if (!insideMountedRoot) {
                invalidDirectory(activity)
                return
            }
        }
        if (candidate.exists() && !candidate.isDirectory) {
            invalidDirectory(activity)
            return
        }
        if (!candidate.exists() && !candidate.mkdirs()) {
            invalidDirectory(activity)
            return
        }
        if (!candidate.isDirectory || !candidate.canWrite() ||
            !AppStorage.isSharedStorageMounted(candidate)
        ) {
            invalidDirectory(activity)
            return
        }
        val current = AppStorage.sharedStorageDirectory(activity).toPath().normalize()
        if (candidate.toPath() == current) {
            Toast.makeText(activity, R.string.public_storage_directory_unchanged, Toast.LENGTH_SHORT).show()
            return
        }
        val gameList = LauncherActivity.obtainGameList(activity, refresh = false)
        if (!gameList.canRelocateStorage() || SaveManagerActivity.hasActiveSaveOperation() ||
            UncensoredPatchManager.isAnyDownloading() || AppUpdater.isDownloadActive() ||
            GameCatalog.isGameProcessRunning(activity)
        ) {
            Toast.makeText(activity, R.string.public_storage_directory_busy, Toast.LENGTH_SHORT).show()
            return
        }
        AppSettings.setPublicStorageDirectory(activity, if (isDefault) null else candidate.absolutePath)
        onApplied()
    }

    private fun invalidDirectory(activity: Activity) {
        Toast.makeText(
            activity,
            R.string.public_storage_directory_invalid_directory,
            Toast.LENGTH_SHORT
        ).show()
    }
}
