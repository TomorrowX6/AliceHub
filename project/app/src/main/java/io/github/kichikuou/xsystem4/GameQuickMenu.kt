package io.github.kichikuou.xsystem4

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView

/** Compact controls above the game's existing scrollable action list. */
internal class GameQuickMenu(private val context: Context, accent: Int) {
    private val ink = Color.WHITE
    private val highlight = Color.rgb(
        (Color.red(accent) + 255) / 2,
        (Color.green(accent) + 255) / 2,
        (Color.blue(accent) + 255) / 2
    )
    private fun dp(value: Int) = UiKit.dpInt(context, value)

    private fun tile(color: Int) = RippleDrawable(
        ColorStateList.valueOf(0x33FFFFFF),
        GradientDrawable().apply {
            cornerRadius = dp(14).toFloat()
            setColor(color)
        }, null
    )

    fun show(
        title: String,
        entries: List<Pair<String, () -> Unit>>,
        translation: Pair<String, () -> Unit>,
        speedPct: Int?,
        setSpeed: (Int) -> Unit
    ): AlertDialog {
        val builder = AlertDialog.Builder(context)
        val header = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(6), dp(14), dp(8))
        }
        val heading = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
        val summary = TextView(context).apply {
            text = title
            textSize = 16f
            setTextColor(ink)
            setTypeface(typeface, Typeface.BOLD)
            maxLines = 2
            setOnClickListener { maxLines = if (maxLines == 2) 4 else 2 }
            ellipsize = TextUtils.TruncateAt.END
        }
        heading.addView(summary, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        lateinit var dialog: AlertDialog
        val close = ImageButton(context).apply {
            setImageResource(R.drawable.ic_close)
            setColorFilter(ink)
            contentDescription = context.getString(android.R.string.cancel)
            background = tile(Color.TRANSPARENT)
            setOnClickListener { dialog.dismiss() }
        }
        heading.addView(close, dp(48), dp(48))
        header.addView(heading)
        header.addView(control(translation.first, false).apply {
            setCompoundDrawablesRelativeWithIntrinsicBounds(R.drawable.ic_language, 0, 0, 0)
            compoundDrawableTintList = ColorStateList.valueOf(highlight)
            compoundDrawablePadding = dp(6)
            setOnClickListener {
                dialog.dismiss()
                translation.second()
            }
        })
        if (speedPct != null) {
            val presets = LinearLayout(context).apply {
                setPadding(0, dp(6), 0, 0)
                isBaselineAligned = false
            }
            for (pct in listOf(100, 150, 200, 300)) {
                val label = GameModifierBridge.formatGameSpeed(pct, compact = true)
                val shortcut = control(label, pct == speedPct).apply {
                    setOnClickListener {
                        dialog.dismiss()
                        setSpeed(pct)
                    }
                }
                presets.addView(shortcut, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f).apply {
                    if (presets.childCount > 0) marginStart = dp(6)
                })
            }
            header.addView(presets)
        }

        val labels = entries.map { it.first }
        val adapter = object : ArrayAdapter<String>(context, android.R.layout.simple_list_item_1, labels) {
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View {
                val row = convertView as? TextView ?: TextView(context).apply {
                    gravity = Gravity.CENTER_VERTICAL
                    minHeight = dp(50)
                    setPadding(dp(18), dp(8), dp(16), dp(8))
                    textSize = 15f
                    setTextColor(ink)
                    setCompoundDrawablesRelativeWithIntrinsicBounds(0, 0, R.drawable.ic_chevron_right, 0)
                    compoundDrawableTintList = ColorStateList.valueOf(0x99FFFFFF.toInt())
                    compoundDrawablePadding = dp(6)
                }
                row.text = getItem(position)?.removeSuffix("…")
                return row
            }
        }
        dialog = builder.setCustomTitle(header)
            .setAdapter(adapter) { _, index -> entries[index].second() }
            .create()
        dialog.show()
        dialog.listView.apply {
            divider = null
            setSelector(tile(0x18FFFFFF))
            setPadding(0, 0, 0, dp(8))
        }
        val config = context.resources.configuration
        dialog.window?.apply {
            setBackgroundDrawable(GradientDrawable().apply {
                cornerRadius = dp(24).toFloat()
                setColor(0xF21B1C24.toInt())
                setStroke(dp(1), 0x30FFFFFF)
            })
            setDimAmount(0.26f)
            val landscape = config.screenWidthDp > config.screenHeightDp
            setGravity(if (landscape) Gravity.END or Gravity.CENTER_VERTICAL else Gravity.CENTER)
            attributes = attributes.apply {
                if (landscape) x = dp(12)
                width = dp(minOf(370, config.screenWidthDp - 24))
                height = ViewGroup.LayoutParams.WRAP_CONTENT
            }
        }
        return dialog
    }

    private fun control(label: String, selected: Boolean) = Button(context).apply {
        text = label
        textSize = 14f
        isAllCaps = false
        letterSpacing = 0f
        minHeight = dp(48)
        stateListAnimator = null
        isSelected = selected
        setTextColor(if (selected) Color.BLACK else ink)
        background = tile(if (selected) highlight else 0x18FFFFFF)
        setPadding(dp(8), dp(6), dp(8), dp(6))
    }
}
