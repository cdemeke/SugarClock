package com.sugarclock.companion.ui.components

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.core.ClockState
import com.sugarclock.companion.core.CompanionSpec
import com.sugarclock.companion.core.FriendlyLabels
import com.sugarclock.companion.core.LiveDisplayPoller
import com.sugarclock.companion.core.PixelPetArtwork
import com.sugarclock.companion.core.SettingsUpdatePhase
import com.sugarclock.companion.core.asDoubleOrNull
import com.sugarclock.companion.core.asIntOrNull
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.util.Locale
import kotlin.math.roundToInt

enum class LedTone(val color: Color) {
    ON(Color(CompanionSpec.DesignTokens.ledMint)),
    LOW(Color(CompanionSpec.DesignTokens.ledLow)),
    AMBER(Color(CompanionSpec.DesignTokens.ledAmber)),
}

sealed interface LedSegment {
    data class Text(val value: String, val tone: LedTone? = null) : LedSegment
    data class Glucose(val value: String, val trend: String?, val delta: String?) : LedSegment
    data object Sun : LedSegment
    data class Pet(val artwork: PixelPetArtwork, val frame: Int? = null) : LedSegment
    data class Bar(val percent: Int, val tone: LedTone = LedTone.ON) : LedSegment
}

enum class LedAnimation { STEADY, BLINK, DIM, FLASH }

/**
 * Single unified 32x8 (or 12x8 mini) LED matrix renderer matching both iOS
 * `PixelMatrixPreview` and `PixelClockArt` with zero code duplication.
 */
@Composable
fun PixelMatrixPreview(
    text: String,
    modifier: Modifier = Modifier,
    tone: LedTone = LedTone.ON,
    columns: Int = 32,
    dim: Boolean = false,
    animation: LedAnimation = LedAnimation.STEADY,
    flashToken: Int = 0,
    brightnessOpacity: Float = 1f,
    cornerRadius: Dp = 20.dp,
    elevatedShadow: Boolean = false,
) {
    val segments = remember(text, tone) {
        if (text.isEmpty()) emptyList() else listOf(LedSegment.Text(text, tone))
    }
    PixelMatrixPreview(
        segments = segments,
        modifier = modifier,
        tone = tone,
        columns = columns,
        dim = dim,
        animation = animation,
        flashToken = flashToken,
        brightnessOpacity = brightnessOpacity,
        cornerRadius = cornerRadius,
        elevatedShadow = elevatedShadow,
    )
}

@Composable
fun PixelMatrixPreview(
    segments: List<LedSegment>,
    modifier: Modifier = Modifier,
    tone: LedTone = LedTone.ON,
    columns: Int = 32,
    dim: Boolean = false,
    animation: LedAnimation = LedAnimation.STEADY,
    flashToken: Int = 0,
    brightnessOpacity: Float = 1f,
    cornerRadius: Dp = 20.dp,
    elevatedShadow: Boolean = false,
) {
    val palette = SugarTheme.colors
    val effectiveAnim = if (dim && animation == LedAnimation.STEADY) LedAnimation.DIM else animation

    val blinkAlpha = if (effectiveAnim == LedAnimation.BLINK) {
        val transition = rememberInfiniteTransition(label = "ledBlink")
        transition.animateFloat(
            initialValue = 1f,
            targetValue = 0.25f,
            animationSpec = infiniteRepeatable(tween(700), RepeatMode.Reverse),
            label = "ledBlinkAlpha",
        ).value
    } else 1f

    var flashAlpha by remember { mutableFloatStateOf(1f) }
    LaunchedEffect(effectiveAnim, flashToken) {
        if (effectiveAnim == LedAnimation.FLASH) {
            repeat(3) {
                flashAlpha = 0.15f
                delay(160)
                flashAlpha = 1f
                delay(200)
            }
        } else {
            flashAlpha = 1f
        }
    }

    val litAlpha = when (effectiveAnim) {
        LedAnimation.DIM -> 0.28f
        LedAnimation.BLINK -> (if (dim) 0.28f else brightnessOpacity) * blinkAlpha
        LedAnimation.FLASH -> (if (dim) 0.28f else brightnessOpacity) * flashAlpha
        LedAnimation.STEADY -> if (dim) 0.28f else brightnessOpacity
    }

    val cols = remember(segments, tone) { buildLedColumns(segments, tone) }
    val startX = maxOf(0, (columns - cols.size) / 2)
    val aspect = if (columns <= 14) 1.48f else 3.05f

    Box(
        modifier = modifier
            .aspectRatio(aspect)
            .let {
                if (elevatedShadow) it.shadow(16.dp, RoundedCornerShape(cornerRadius)) else it
            }
            .clip(RoundedCornerShape(cornerRadius))
            .background(palette.ledBody)
            .border(1.2.dp, Color.White.copy(alpha = 0.09f), RoundedCornerShape(cornerRadius)),
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val padX = size.width * if (columns <= 14) 0.10f else 0.068f
            val padY = size.height * 0.17f
            val gridW = size.width - padX * 2f
            val gridH = size.height - padY * 2f
            val step = minOf(gridW / columns.toFloat(), gridH / 8f)
            val totalW = step * columns.toFloat()
            val totalH = step * 8f
            val originX = (size.width - totalW) / 2f
            val originY = (size.height - totalH) / 2f
            val pw = step * 0.76f
            val ph = step * 0.76f
            val cr = CornerRadius(maxOf(1f, pw * 0.24f))
            val offColor = palette.ledOff

            for (y in 0 until 8) {
                for (x in 0 until columns) {
                    val left = originX + x * step + (step - pw) / 2f
                    val top = originY + y * step + (step - ph) / 2f
                    val srcX = x - startX
                    val litColor = if (srcX in cols.indices) cols[srcX][y] else null
                    val fill = litColor?.copy(alpha = litAlpha) ?: offColor
                    drawRoundRect(
                        color = fill,
                        topLeft = Offset(left, top),
                        size = Size(pw, ph),
                        cornerRadius = cr,
                    )
                }
            }
        }
    }
}

private fun buildLedColumns(segments: List<LedSegment>, defaultTone: LedTone): List<Array<Color?>> {
    val cols = ArrayList<Array<Color?>>()
    fun gap() { cols.add(arrayOfNulls(8)) }

    segments.forEachIndexed { segIndex, seg ->
        if (segIndex > 0) gap()
        when (seg) {
            is LedSegment.Text -> {
                val color = (seg.tone ?: defaultTone).color
                seg.value.forEachIndexed { i, ch ->
                    val rows = CompanionSpec.ledGlyphs[ch] ?: CompanionSpec.ledGlyphs[ch.uppercaseChar()]
                    if (rows != null && rows.isNotEmpty()) {
                        val w = rows[0].length
                        for (x in 0 until w) {
                            val column = arrayOfNulls<Color>(8)
                            for (y in 0 until minOf(7, rows.size)) {
                                if (rows[y][x] == '#') column[y] = color
                            }
                            cols.add(column)
                        }
                        if (i < seg.value.length - 1) gap()
                    }
                }
            }
            is LedSegment.Glucose -> {
                val tight = seg.value.count { it.isDigit() } == 3 && seg.delta?.count { it.isDigit() } == 3
                val masks = CompanionSpec.glucoseColumns
                fun column(mask: Int) {
                    cols.add(Array<Color?>(8) { if ((mask and (1 shl it)) != 0) defaultTone.color else null })
                }
                fun append(text: String, font: String) {
                    for (ch in text) {
                        if (ch == '.' && font != "large") {
                            cols.last()[if (font == "small") 6 else 7] = defaultTone.color
                        } else {
                            masks[font + ch]?.forEach(::column)
                            gap()
                        }
                    }
                }
                append(seg.value, if (seg.delta == null) "large" else if (tight) "narrow" else "tall")
                if (seg.delta == null) gap()
                val arrow = masks[(if (tight) "tight" else "") + seg.trend]
                (arrow ?: if (seg.delta == null) List(5) { 0 } else emptyList()).forEach(::column)
                if (seg.delta != null) {
                    gap()
                    append(seg.delta, "small")
                    cols.removeAt(cols.lastIndex)
                }
            }
            LedSegment.Sun -> {
                val sunColor = Color(CompanionSpec.DesignTokens.ledSun)
                val rows = CompanionSpec.sunSprite
                val w = rows[0].length
                for (x in 0 until w) {
                    val column = arrayOfNulls<Color>(8)
                    for (y in rows.indices) {
                        if (rows[y][x] == 's') column[y] = sunColor
                    }
                    cols.add(column)
                }
            }
            is LedSegment.Pet -> {
                val pixels = seg.artwork.pixels(seg.frame)
                var minX = 31
                var maxX = 0
                for (y in 0 until 8) {
                    for (x in 0 until 32) {
                        if (pixels[y * 32 + x] != 0) {
                            if (x < minX) minX = x
                            if (x > maxX) maxX = x
                        }
                    }
                }
                if (minX <= maxX) {
                    for (x in minX..maxX) {
                        val column = arrayOfNulls<Color>(8)
                        for (y in 0 until 8) {
                            val rgb = pixels[y * 32 + x]
                            if (rgb != 0) column[y] = Color(0xFF000000L or rgb.toLong())
                        }
                        cols.add(column)
                    }
                }
            }
            is LedSegment.Bar -> {
                val n = 14
                val filled = (seg.percent.coerceIn(0, 100) / 100.0 * n).roundToInt()
                val c = seg.tone.color
                for (x in 0 until n) {
                    val column = arrayOfNulls<Color>(8)
                    if (x < filled) {
                        for (y in 1..5) column[y] = c
                    }
                    cols.add(column)
                }
            }
        }
    }
    return cols
}

/**
 * Animated 10 FPS Pixel Pet preview matching firmware cadence.
 * Automatically pauses when inactive or not selected.
 */
@Composable
fun AnimatedPetMatrixPreview(
    artwork: PixelPetArtwork,
    animated: Boolean,
    modifier: Modifier = Modifier,
    columns: Int = 32,
    dim: Boolean = false,
    cornerRadius: Dp = 20.dp,
) {
    var frame by remember(artwork, animated) { mutableIntStateOf(0) }
    LaunchedEffect(artwork, animated) {
        if (!animated) return@LaunchedEffect
        while (true) {
            delay(100)
            frame = (frame + 1) % 720
        }
    }
    PixelMatrixPreview(
        segments = listOf(LedSegment.Pet(artwork, if (animated) frame else null)),
        modifier = modifier,
        columns = columns,
        dim = dim,
        cornerRadius = cornerRadius,
    )
}

/**
 * Real-time 32x8 LED matrix mirror shown inside the night hero at the top of `DeviceDashboardScreen`.
 */
@Composable
fun LiveClockDisplayCard(
    coordinator: ClockCoordinator,
    state: ClockState,
    modifier: Modifier = Modifier,
    previewMode: Boolean = false,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()
    val poller = remember(coordinator) { LiveDisplayPoller(scope) }
    val liveState by poller.state.collectAsState()
    val lifecycleOwner = LocalLifecycleOwner.current
    val clockHost = if (state.sessionReady) state.activeLink?.host else null

    LaunchedEffect(clockHost, state.selected?.id, state.sessionReady, state.busy, state.settingsUpdatePhase, previewMode) {
        if (previewMode) {
            poller.loadSamplePreviewFrame()
        } else if (state.sessionReady && !state.busy && state.settingsUpdatePhase == SettingsUpdatePhase.IDLE) {
            poller.start(clockHost, state.selected?.id)
        } else {
            poller.stop(clearFrame = !state.sessionReady)
        }
    }

    DisposableEffect(lifecycleOwner, poller) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP) poller.stop(clearFrame = false)
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
            poller.stop(clearFrame = false)
        }
    }

    Column(
        modifier = modifier.fillMaxWidth(),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .shadow(16.dp, RoundedCornerShape(22.dp))
                .clip(RoundedCornerShape(22.dp))
                .background(palette.ledBody)
                .border(1.4.dp, Color.White.copy(alpha = 0.09f), RoundedCornerShape(22.dp))
                .padding(horizontal = 14.dp, vertical = 12.dp),
        ) {
            if (liveState.hasFrame) {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .aspectRatio(4f)
                        .clip(RoundedCornerShape(10.dp))
                        .semantics {
                            contentDescription = if (liveState.live) {
                                if (liveState.modeName.isEmpty()) "Live clock display" else "Live clock display: ${liveState.modeName}"
                            } else "Old clock display frame (reconnecting)"
                        },
                ) {
                    Canvas(
                        modifier = Modifier
                            .fillMaxSize()
                            .alpha(if (liveState.live) 1f else 0.45f),
                    ) {
                        drawRect(Color(0xFF080A0A))
                        val rgb = liveState.rgb
                        if (rgb.size != LiveDisplayPoller.BYTE_COUNT) return@Canvas
                        val cellW = size.width / LiveDisplayPoller.COLUMNS
                        val cellH = size.height / LiveDisplayPoller.ROWS
                        val insetX = cellW * 0.11f
                        val insetY = cellH * 0.11f
                        val pw = maxOf(1f, cellW - insetX * 2f)
                        val ph = maxOf(1f, cellH - insetY * 2f)
                        val cr = CornerRadius(minOf(pw, ph) * 0.24f)
                        val offColor = Color(0xFF161C19)
                        for (y in 0 until LiveDisplayPoller.ROWS) {
                            for (x in 0 until LiveDisplayPoller.COLUMNS) {
                                val base = (y * LiveDisplayPoller.COLUMNS + x) * 3
                                val r = rgb[base].toInt() and 0xFF
                                val g = rgb[base + 1].toInt() and 0xFF
                                val b = rgb[base + 2].toInt() and 0xFF
                                val color = if (r == 0 && g == 0 && b == 0) offColor else Color(r, g, b)
                                drawRoundRect(
                                    color = color,
                                    topLeft = Offset(x * cellW + insetX, y * cellH + insetY),
                                    size = Size(pw, ph),
                                    cornerRadius = cr,
                                )
                            }
                        }
                    }
                    if (!liveState.live) {
                        Text(
                            text = "Last frame",
                            fontSize = 10.sp,
                            fontWeight = FontWeight.Bold,
                            color = Color.White.copy(alpha = 0.9f),
                            modifier = Modifier
                                .align(Alignment.TopEnd)
                                .padding(6.dp)
                                .clip(CircleShape)
                                .background(Color.Black.copy(alpha = 0.72f))
                                .padding(horizontal = 7.dp, vertical = 3.dp),
                        )
                    }
                }
            } else {
                FallbackMatrixPlaceholder(
                    state = state,
                    clockHost = clockHost,
                    modifier = Modifier
                        .fillMaxWidth()
                        .aspectRatio(4f)
                        .clip(RoundedCornerShape(10.dp)),
                )
            }
        }

        // Step arrows + page indicator pills (matches embeddedInHero in iOS)
        Row(
            horizontalArrangement = Arrangement.spacedBy(14.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (clockHost != null || previewMode) {
                StepButton(
                    icon = Icons.AutoMirrored.Rounded.KeyboardArrowLeft,
                    label = "Previous clock screen",
                    enabled = !liveState.switching && clockHost != null,
                    onClick = { scope.launch { poller.step("prev", coordinator) } },
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Box(modifier = Modifier.size(18.dp, 6.dp).clip(CircleShape).background(Color.White))
                repeat(3) {
                    Box(modifier = Modifier.size(6.dp).clip(CircleShape).background(Color.White.copy(alpha = 0.3f)))
                }
            }
            if (clockHost != null || previewMode) {
                StepButton(
                    icon = Icons.AutoMirrored.Rounded.KeyboardArrowRight,
                    label = "Next clock screen",
                    enabled = !liveState.switching && clockHost != null,
                    onClick = { scope.launch { poller.step("next", coordinator) } },
                )
            }
        }
    }
}

@Composable
private fun StepButton(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    Box(
        modifier = Modifier
            .size(34.dp, 30.dp)
            .clip(CircleShape)
            .background(Color.White.copy(alpha = 0.15f))
            .clickable(enabled = enabled, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            imageVector = icon,
            contentDescription = null,
            tint = Color.White,
            modifier = Modifier.size(18.dp),
        )
    }
}

@Composable
private fun FallbackMatrixPlaceholder(
    state: ClockState,
    clockHost: String?,
    modifier: Modifier = Modifier,
) {
    val palette = SugarTheme.colors
    Box(
        modifier = modifier.background(Color(0xFF08090A)),
        contentAlignment = Alignment.Center,
    ) {
        val g = state.status["glucose"].asIntOrNull()
        if (g != null && g > 0 && state.status["data_received"] != false) {
            val staleTimeoutMs = (state.settings["stale_timeout_min"].asIntOrNull() ?: 20) * 60_000.0
            val ageMs = state.status["data_age_ms"].asDoubleOrNull()
            val isStale = state.status["display_state"] == "STALE" || (ageMs != null && ageMs > staleTimeoutMs)
            val isFreshLive = state.sessionReady && !isStale
            val useMMOL = state.settings["use_mmol"] == true
            val formatted = if (useMMOL) String.format(Locale.US, "%.1f", g / 18.0) else "$g"
            val fg = if (isFreshLive) palette.ledMint else Color.White.copy(alpha = 0.45f)
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Row(
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = formatted,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 26.sp,
                        fontWeight = FontWeight.Bold,
                        color = fg,
                    )
                    val arrow = FriendlyLabels.trendArrow(state.status["trend"] as? String)
                    if (arrow.isNotEmpty()) {
                        Text(text = arrow, fontSize = 20.sp, fontWeight = FontWeight.Bold, color = fg)
                    }
                    val delta = state.status["delta"].asIntOrNull()
                    if (state.settings["show_delta"] == true && state.status["delta_valid"] == true && delta != null) {
                        val change = if (useMMOL) String.format(Locale.US, "%+.1f", delta / 18.0)
                                     else String.format(Locale.US, "%+d", delta)
                        Text(text = change, fontSize = 18.sp, fontFamily = FontFamily.Monospace, color = fg)
                    }
                }
                if (!isFreshLive) {
                    Text(
                        text = if (state.sessionReady) "Old reading" else "Offline · Last reading",
                        fontSize = 10.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = Color.White.copy(alpha = 0.5f),
                    )
                }
            }
        } else {
            Row(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (clockHost != null) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(14.dp),
                        strokeWidth = 2.dp,
                        color = Color.White.copy(alpha = 0.6f),
                    )
                }
                Text(
                    text = when {
                        clockHost != null -> "Loading display…"
                        state.sessionReady -> "Connected via Bluetooth"
                        else -> "Not connected"
                    },
                    fontFamily = FontFamily.Monospace,
                    fontSize = 12.sp,
                    color = Color.White.copy(alpha = 0.55f),
                )
            }
        }
    }
}
