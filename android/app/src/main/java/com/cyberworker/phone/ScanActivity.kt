package com.cyberworker.phone

import android.Manifest
import android.animation.ObjectAnimator
import android.animation.ValueAnimator
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.View
import android.widget.FrameLayout
import android.widget.ImageView
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.Preview
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import java.util.concurrent.Executors
import zxingcpp.BarcodeReader

/** 扫电脑上的配对二维码：全屏相机，认到我们的码就带着内容回去。 */
class ScanActivity : ComponentActivity() {
    private val worker = Executors.newSingleThreadExecutor()
    private lateinit var root: FrameLayout
    private lateinit var hint: android.widget.TextView
    private var done = false
    private val nightly by lazy { alwaysDark() }  // 盖在相机画面上的字和按钮
    private val ask = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> if (ok) scan() else refused() }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        wearLook()
        root = FrameLayout(this).apply { setBackgroundColor(getColor(R.color.bg)) }
        setContentView(root, fill())
        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) scan() else ask.launch(Manifest.permission.CAMERA)
    }

    override fun onDestroy() {
        super.onDestroy()
        worker.shutdown()
    }

    private fun refused() {
        root.removeAllViews()
        root.setBackgroundColor(getColor(R.color.bg))
        barIcons(light = dark)
        val page = page("没有相机权限", "扫码要用相机，在系统设置里允许一下", listOf(
            button("去设置里打开", null, true) { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null))); finish() }
                .also { it.layoutParams = android.widget.LinearLayout.LayoutParams(-1, dp(52)) }))
        val box = FrameLayout(this).apply { addView(page, fill()) }
        root.addView(box, fill())
        fitInsets(box)
    }

    private fun scan() {
        root.removeAllViews()
        root.setBackgroundColor(Color.BLACK)
        barIcons(light = true)
        val preview = PreviewView(this)
        root.addView(preview, fill())
        root.addView(Viewfinder(nightly), fill())
        val over = FrameLayout(this)
        hint = nightly.label(HINT, 16f, R.color.text, bold = true).apply { gravity = Gravity.CENTER }
        over.addView(hint, FrameLayout.LayoutParams(-1, -2, Gravity.CENTER).apply { bottomMargin = dp(190 * 2) / 2 + dp(130) })
        over.addView(round(R.drawable.ic_back, "返回") { finish() }, FrameLayout.LayoutParams(dp(44), dp(44)).apply { setMargins(dp(12), dp(12), 0, 0) })
        val torch = round(R.drawable.ic_torch, "手电筒") {}
        over.addView(torch, FrameLayout.LayoutParams(dp(56), dp(56), Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL).apply { bottomMargin = dp(40) })
        root.addView(over, fill())
        fitInsets(over)

        val ready = ProcessCameraProvider.getInstance(this)
        ready.addListener({
            val provider = ready.get()
            val view = Preview.Builder().build().also { it.surfaceProvider = preview.surfaceProvider }
            val sharp = ResolutionSelector.Builder().setResolutionStrategy(
                ResolutionStrategy(android.util.Size(1920, 1080), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER)).build()
            val frames = ImageAnalysis.Builder().setResolutionSelector(sharp).build()
            val reader = BarcodeReader().apply { options.formats = setOf(BarcodeReader.Format.QR_CODE) }
            frames.setAnalyzer(worker) { image ->
                val text = image.use { runCatching { reader.read(it) }.getOrDefault(emptyList()) }.firstNotNullOfOrNull { it.text }
                if (text != null) root.post { read(text) }
            }
            try {
                provider.unbindAll()
                val camera = provider.bindToLifecycle(this, CameraSelector.DEFAULT_BACK_CAMERA, view, frames)
                torch.visibility = if (camera.cameraInfo.hasFlashUnit()) View.VISIBLE else View.GONE
                torch.setOnClickListener { camera.cameraControl.enableTorch(camera.cameraInfo.torchState.value != 1) }
            } catch (_: IllegalArgumentException) {
                hint.text = "这台设备没有能用的相机"
            }
        }, mainExecutor)
    }

    private fun read(text: String) {
        if (done || isFinishing) return
        if (Invite.parse(text) == null) {
            hint.text = "这不是连手机的码，在电脑上点 ⋯ › 连手机"
            root.removeCallbacks(restore)
            root.postDelayed(restore, 3000)
            return
        }
        done = true
        root.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
        setResult(RESULT_OK, Intent().putExtra(EXTRA, text))
        finish()
    }

    private val restore = Runnable { hint.text = HINT }

    private fun round(icon: Int, name: String, act: () -> Unit) = ImageView(this).apply {
        setImageResource(icon)
        scaleType = ImageView.ScaleType.CENTER
        background = nightly.shape(R.color.card2, 28)
        contentDescription = name
        setOnClickListener { act() }
    }

    companion object {
        const val EXTRA = "text"
        private const val HINT = "对准电脑上的二维码"
    }
}

/** 取景框：四个绿色圆角角标和一条上下走的扫描线。 */
private class Viewfinder(context: android.content.Context) : View(context) {
    private val pen = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = context.getColor(R.color.accent)
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
    }
    private var at = .5f
        set(v) { field = v; invalidate() }
    private val move = ValueAnimator.ofFloat(.08f, .92f).apply {
        duration = 2200
        repeatMode = ObjectAnimator.REVERSE
        repeatCount = ObjectAnimator.INFINITE
        addUpdateListener { at = it.animatedValue as Float }
    }

    override fun onAttachedToWindow() { super.onAttachedToWindow(); move.start() }
    override fun onDetachedFromWindow() { move.cancel(); super.onDetachedFromWindow() }

    override fun onDraw(canvas: Canvas) {
        val half = context.dp(115).toFloat()
        val arm = context.dp(36).toFloat()
        val r = context.dp(12).toFloat()
        canvas.translate(width / 2f, height / 2f)
        pen.strokeWidth = context.dp(4).toFloat()
        val corner = Path().apply { moveTo(-half, -half + arm); lineTo(-half, -half + r); quadTo(-half, -half, -half + r, -half); lineTo(-half + arm, -half) }
        repeat(4) { canvas.drawPath(corner, pen); canvas.rotate(90f) }
        pen.strokeWidth = context.dp(2).toFloat()
        val y = -half + at * half * 2
        canvas.drawLine(-half + arm / 3, y, half - arm / 3, y, pen)
    }
}
