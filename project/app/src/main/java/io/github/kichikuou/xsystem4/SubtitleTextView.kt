package io.github.kichikuou.xsystem4

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.util.AttributeSet
import android.util.TypedValue
import android.view.Gravity
import android.widget.TextView
import kotlin.math.roundToInt

/** The preview and in-game translation use the same type, outline and container. */
class SubtitleTextView @JvmOverloads constructor(
    context: Context, attrs: AttributeSet? = null
) : TextView(context, attrs) {
    private var outlined = false

    fun style(original: TextView, fontSp: Int, transparent: Boolean, bold: Boolean,
              outline: Boolean, centered: Boolean) {
        outlined = outline
        gravity = Gravity.TOP or (if (centered) Gravity.CENTER_HORIZONTAL else Gravity.START)
        original.gravity = gravity
        typeface = if (bold) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
        setTextSize(TypedValue.COMPLEX_UNIT_SP, fontSp.toFloat())
        original.setTextSize(TypedValue.COMPLEX_UNIT_SP, (fontSp - 3f).coerceAtLeast(10f))
        if (transparent) {
            setShadowLayer(UiKit.dp(context, 3f).coerceAtLeast(4f), 0f, UiKit.dp(context, 1f), 0xF5000000.toInt())
        } else {
            setShadowLayer(0f, 0f, 0f, Color.TRANSPARENT)
        }
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        // Reuse TextView's line breaks and ellipsis. The normal pass fills the glyphs.
        val lines = layout
        if (outlined && lines != null) {
            val saved = canvas.save()
            val ink = paint.color
            val width = paint.strokeWidth
            val join = paint.strokeJoin
            val style = paint.style
            try {
                canvas.translate(compoundPaddingLeft.toFloat(), extendedPaddingTop.toFloat())
                paint.style = Paint.Style.STROKE
                paint.strokeJoin = Paint.Join.ROUND
                paint.strokeWidth = textSize * 0.13f
                paint.color = Color.BLACK
                lines.draw(canvas)
            } finally {
                paint.style = style
                paint.strokeWidth = width
                paint.strokeJoin = join
                paint.color = ink
                canvas.restoreToCount(saved)
            }
        }
        super.onDraw(canvas)
    }

    companion object {
        fun plate(context: Context, percent: Int) = GradientDrawable().apply {
            cornerRadius = UiKit.dp(context, 14f)
            setColor(UiKit.withAlpha(0x10141B, (percent * 2.55f).roundToInt()))
            setStroke(UiKit.dpInt(context, 1), 0x44FFFFFF)
        }
    }
}
