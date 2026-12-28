package com.sugarclock.companion.ui.components

import android.app.Activity
import androidx.compose.runtime.SideEffect
import androidx.compose.ui.platform.LocalView
import androidx.core.view.WindowCompat
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.sugarclock.companion.core.CompanionSpec

@Immutable
data class SugarPalette(
    val isDark: Boolean,
    val background: Color,
    val surface: Color,
    val card: Color,
    val input: Color,
    val border: Color,
    val accent: Color,
    val accentTint: Color,
    val text: Color,
    val secondary: Color,
    val buttonText: Color,
    val dangerTint: Color,
    val warningTint: Color,
    val segmentedTrack: Color,
) {
    val heroGreen = Color(CompanionSpec.DesignTokens.heroGreen)
    val heroGreenSoft = Color(CompanionSpec.DesignTokens.heroGreenSoft)
    val heroNight = Color(CompanionSpec.DesignTokens.heroNight)
    val heroNightSoft = Color(CompanionSpec.DesignTokens.heroNightSoft)
    val ledBody = Color(CompanionSpec.DesignTokens.ledBody)
    val ledOff = Color(CompanionSpec.DesignTokens.ledOff)
    val ledMint = Color(CompanionSpec.DesignTokens.ledMint)
    val ledLow = Color(CompanionSpec.DesignTokens.ledLow)
    val ledAmber = Color(CompanionSpec.DesignTokens.ledAmber)
    val ledSun = Color(CompanionSpec.DesignTokens.ledSun)
    val dockBackground = Color(CompanionSpec.DesignTokens.dockBackground)
    val amberText = Color(CompanionSpec.DesignTokens.amberText)
    val dangerRed = Color(CompanionSpec.DesignTokens.dangerRed)

    companion object {
        private fun pick(token: CompanionSpec.AdaptiveColor, dark: Boolean): Color =
            Color(if (dark) token.dark else token.light)

        fun forTheme(dark: Boolean): SugarPalette = SugarPalette(
            isDark = dark,
            background = pick(CompanionSpec.DesignTokens.background, dark),
            surface = pick(CompanionSpec.DesignTokens.surface, dark),
            card = pick(CompanionSpec.DesignTokens.card, dark),
            input = pick(CompanionSpec.DesignTokens.input, dark),
            border = pick(CompanionSpec.DesignTokens.border, dark),
            accent = pick(CompanionSpec.DesignTokens.accent, dark),
            accentTint = pick(CompanionSpec.DesignTokens.accentTint, dark),
            text = pick(CompanionSpec.DesignTokens.text, dark),
            secondary = pick(CompanionSpec.DesignTokens.secondary, dark),
            buttonText = pick(CompanionSpec.DesignTokens.buttonText, dark),
            dangerTint = pick(CompanionSpec.DesignTokens.dangerTint, dark),
            warningTint = pick(CompanionSpec.DesignTokens.warningTint, dark),
            segmentedTrack = pick(CompanionSpec.DesignTokens.segmentedTrack, dark),
        )
    }
}

val LocalSugarPalette = staticCompositionLocalOf { SugarPalette.forTheme(false) }

object SugarTheme {
    val colors: SugarPalette
        @Composable get() = LocalSugarPalette.current
}

@Composable
fun SugarClockTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    val palette = remember(darkTheme) { SugarPalette.forTheme(darkTheme) }
    val materialScheme = if (darkTheme) {
        darkColorScheme(
            primary = palette.accent,
            onPrimary = palette.buttonText,
            background = palette.background,
            onBackground = palette.text,
            surface = palette.surface,
            onSurface = palette.text,
            surfaceVariant = palette.card,
            onSurfaceVariant = palette.secondary,
            outline = palette.border,
            error = palette.dangerRed,
        )
    } else {
        lightColorScheme(
            primary = palette.accent,
            onPrimary = palette.buttonText,
            background = palette.background,
            onBackground = palette.text,
            surface = palette.surface,
            onSurface = palette.text,
            surfaceVariant = palette.card,
            onSurfaceVariant = palette.secondary,
            outline = palette.border,
            error = palette.dangerRed,
        )
    }
    CompositionLocalProvider(LocalSugarPalette provides palette) {
        MaterialTheme(colorScheme = materialScheme, content = content)
    }
}

enum class HeroStyle(val heightDp: Dp, val sunSizeDp: Dp, val dipDp: Dp) {
    COMPACT(238.dp, 180.dp, 26.dp),
    MID(322.dp, 232.dp, 26.dp),
    TALL(380.dp, 260.dp, 34.dp),
    MEDIUM_TALL(332.dp, 232.dp, 34.dp),
    NONE(0.dp, 0.dp, 0.dp),
}

enum class HeroTone { GREEN, NIGHT }

/**
 * Single unified curved-hero screen shell used across ALL main screens AND onboarding screens.
 * Eliminates the Swift duplication between `AppHeroShell` and `OnboardingFlowView`'s custom hero.
 */
@Composable
fun SugarHeroShell(
    hero: HeroStyle,
    tone: HeroTone = HeroTone.NIGHT,
    showBack: Boolean = true,
    backIcon: ImageVector = Icons.AutoMirrored.Rounded.KeyboardArrowLeft,
    backLabel: String = "Back",
    onBack: (() -> Unit)? = null,
    stepNumber: Int? = null,
    totalSteps: Int = 5,
    heroArt: @Composable BoxScope.() -> Unit = {},
    topRight: @Composable () -> Unit = {},
    bottomDock: @Composable () -> Unit = {},
    actions: @Composable ColumnScope.() -> Unit = {},
    content: @Composable ColumnScope.() -> Unit,
) {
    val palette = SugarTheme.colors
    val view = LocalView.current
    if (!view.isInEditMode) {
        val lightStatus = hero == HeroStyle.NONE && !palette.isDark
        val lightNav = !palette.isDark
        SideEffect {
            val window = (view.context as? Activity)?.window ?: return@SideEffect
            val controller = WindowCompat.getInsetsController(window, view)
            controller.isAppearanceLightStatusBars = lightStatus
            controller.isAppearanceLightNavigationBars = lightNav
        }
    }
    val baseColor = if (tone == HeroTone.GREEN) palette.heroGreen else palette.heroNight
    val sunColor = if (tone == HeroTone.GREEN) palette.heroGreenSoft else palette.heroNightSoft
    val statusTop = WindowInsets.statusBars.asPaddingValues().calculateTopPadding()
    val effectiveHeroHeight = if (hero == HeroStyle.NONE) 0.dp else hero.heightDp + statusTop

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(palette.background),
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .imePadding(),
        ) {
            if (hero != HeroStyle.NONE) {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(effectiveHeroHeight),
                ) {
                    Canvas(modifier = Modifier.fillMaxSize()) {
                        val dipPx = hero.dipDp.toPx()
                        val w = size.width
                        val h = size.height
                        val path = Path().apply {
                            moveTo(0f, 0f)
                            lineTo(w, 0f)
                            lineTo(w, h - dipPx)
                            quadraticTo(w / 2f, h + dipPx * 0.85f, 0f, h - dipPx)
                            close()
                        }
                        drawPath(path = path, color = baseColor)
                    }

                    Box(
                        modifier = Modifier
                            .fillMaxSize()
                            .padding(top = statusTop + 52.dp, bottom = 18.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        if (hero.sunSizeDp > 0.dp) {
                            Box(
                                modifier = Modifier
                                    .size(hero.sunSizeDp)
                                    .clip(CircleShape)
                                    .background(sunColor),
                            )
                        }
                        heroArt()
                    }

                    HeroTopBar(
                        statusTop = statusTop,
                        onDark = true,
                        showBack = showBack,
                        backIcon = backIcon,
                        backLabel = backLabel,
                        onBack = onBack,
                        stepNumber = stepNumber,
                        totalSteps = totalSteps,
                        topRight = topRight,
                    )
                }
            } else {
                HeroTopBar(
                    statusTop = statusTop,
                    onDark = false,
                    showBack = showBack,
                    backIcon = backIcon,
                    backLabel = backLabel,
                    onBack = onBack,
                    stepNumber = stepNumber,
                    totalSteps = totalSteps,
                    topRight = topRight,
                )
            }

            Column(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Column(
                    modifier = Modifier
                        .widthIn(max = 760.dp)
                        .fillMaxWidth()
                        .padding(
                            start = 22.dp,
                            end = 22.dp,
                            top = if (hero == HeroStyle.NONE) 10.dp else 16.dp,
                            bottom = 24.dp,
                        ),
                    verticalArrangement = Arrangement.spacedBy(18.dp),
                    content = content,
                )
            }

            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(palette.background)
                    .navigationBarsPadding(),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                bottomDock()
                Column(
                    modifier = Modifier
                        .widthIn(max = 760.dp)
                        .fillMaxWidth()
                        .padding(horizontal = 22.dp)
                        .padding(bottom = 12.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                    content = actions,
                )
            }
        }
    }
}

@Composable
private fun HeroTopBar(
    statusTop: Dp,
    onDark: Boolean,
    showBack: Boolean,
    backIcon: ImageVector,
    backLabel: String,
    onBack: (() -> Unit)?,
    stepNumber: Int?,
    totalSteps: Int,
    topRight: @Composable () -> Unit,
) {
    val palette = SugarTheme.colors
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = 16.dp, end = 16.dp, top = statusTop + 10.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (showBack && onBack != null) {
            Box(
                modifier = Modifier
                    .size(40.dp)
                    .clip(CircleShape)
                    .background(if (onDark) Color.White.copy(alpha = 0.16f) else palette.surface)
                    .clickable(role = Role.Button, onClick = onBack)
                    .semantics { contentDescription = backLabel },
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    imageVector = backIcon,
                    contentDescription = null,
                    tint = if (onDark) Color.White else palette.text,
                    modifier = Modifier.size(22.dp),
                )
            }
        } else {
            Spacer(modifier = Modifier.size(40.dp))
        }

        Spacer(modifier = Modifier.weight(1f))

        if (stepNumber != null) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(5.dp),
                modifier = Modifier.semantics { contentDescription = "Step $stepNumber of $totalSteps" },
            ) {
                for (idx in 1..totalSteps) {
                    Box(
                        modifier = Modifier
                            .width(20.dp)
                            .height(4.dp)
                            .clip(CircleShape)
                            .background(
                                if (idx <= stepNumber) Color.White else Color.White.copy(alpha = 0.30f)
                            ),
                    )
                }
            }
        }

        Spacer(modifier = Modifier.weight(1f))

        Box(modifier = Modifier.heightIn(min = 40.dp), contentAlignment = Alignment.CenterEnd) {
            topRight()
        }
    }
}

@Composable
fun SugarHeroIconButton(
    icon: ImageVector,
    contentDescription: String,
    onDark: Boolean = true,
    onClick: () -> Unit,
) {
    val palette = SugarTheme.colors
    Box(
        modifier = Modifier
            .size(40.dp)
            .clip(CircleShape)
            .background(if (onDark) Color.White.copy(alpha = 0.16f) else palette.surface)
            .clickable(role = Role.Button, onClick = onClick)
            .semantics { this.contentDescription = contentDescription },
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            imageVector = icon,
            contentDescription = null,
            tint = if (onDark) Color.White else palette.text,
            modifier = Modifier.size(20.dp),
        )
    }
}

@Composable
fun SugarHeroBadge(
    icon: ImageVector,
    color: Color = SugarTheme.colors.accent,
    size: Dp = 88.dp,
    iconSize: Dp = 36.dp,
) {
    Surface(
        modifier = Modifier
            .size(size)
            .shadow(14.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.25f)),
        shape = CircleShape,
        color = Color.White,
    ) {
        Box(contentAlignment = Alignment.Center) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = color,
                modifier = Modifier.size(iconSize),
            )
        }
    }
}

enum class SugarButtonVariant { PRIMARY, SECONDARY, TERTIARY, DESTRUCTIVE_TERTIARY }

@Composable
fun SugarButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    variant: SugarButtonVariant = SugarButtonVariant.PRIMARY,
    enabled: Boolean = true,
    loading: Boolean = false,
    leadingIcon: ImageVector? = null,
) {
    val palette = SugarTheme.colors
    when (variant) {
        SugarButtonVariant.TERTIARY, SugarButtonVariant.DESTRUCTIVE_TERTIARY -> {
            val fg = if (variant == SugarButtonVariant.DESTRUCTIVE_TERTIARY) palette.dangerRed else palette.secondary
            TextButton(
                onClick = onClick,
                enabled = enabled && !loading,
                modifier = modifier
                    .fillMaxWidth()
                    .heightIn(min = 44.dp),
                shape = CircleShape,
            ) {
                if (loading) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(16.dp),
                        strokeWidth = 2.dp,
                        color = fg,
                    )
                    Spacer(Modifier.width(8.dp))
                } else if (leadingIcon != null) {
                    Icon(leadingIcon, contentDescription = null, tint = fg, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                }
                Text(
                    text = text,
                    color = fg.copy(alpha = if (enabled) 1f else 0.4f),
                    fontSize = 15.5.sp,
                    fontWeight = FontWeight.Medium,
                )
            }
        }
        SugarButtonVariant.PRIMARY, SugarButtonVariant.SECONDARY -> {
            val prominent = variant == SugarButtonVariant.PRIMARY
            val bg = if (prominent) palette.accent else palette.accentTint
            val fg = if (prominent) palette.buttonText else palette.accent
            Button(
                onClick = onClick,
                enabled = enabled && !loading,
                modifier = modifier
                    .fillMaxWidth()
                    .height(54.dp),
                shape = CircleShape,
                colors = ButtonDefaults.buttonColors(
                    containerColor = bg,
                    contentColor = fg,
                    disabledContainerColor = bg.copy(alpha = 0.42f),
                    disabledContentColor = fg.copy(alpha = 0.7f),
                ),
                elevation = ButtonDefaults.buttonElevation(0.dp, 0.dp, 0.dp),
                contentPadding = PaddingValues(horizontal = 20.dp),
            ) {
                if (loading) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(18.dp),
                        strokeWidth = 2.2.dp,
                        color = fg,
                    )
                    Spacer(Modifier.width(8.dp))
                } else if (leadingIcon != null) {
                    Icon(leadingIcon, contentDescription = null, tint = fg, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                }
                Text(
                    text = text,
                    fontSize = 16.5.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@Composable
fun SugarSectionHeader(title: String, modifier: Modifier = Modifier) {
    Text(
        text = title,
        fontSize = 13.sp,
        fontWeight = FontWeight.SemiBold,
        color = SugarTheme.colors.secondary,
        modifier = modifier
            .padding(start = 6.dp)
            .semantics { heading() },
    )
}

@Composable
fun SugarGroup(
    modifier: Modifier = Modifier,
    title: String? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val palette = SugarTheme.colors
    Column(modifier = modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (title != null) SugarSectionHeader(title)
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(18.dp))
                .background(palette.surface),
            content = content,
        )
    }
}

@Composable
fun SugarDivider(inset: Dp = 0.dp) {
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = inset)
            .height(1.dp)
            .background(SugarTheme.colors.border.copy(alpha = 0.75f)),
    )
}

@Composable
fun SugarListRow(
    title: String,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    sourceBrand: Int? = null,
    subtitle: String? = null,
    subtitleColor: Color = SugarTheme.colors.secondary,
    value: String? = null,
    valueColor: Color = SugarTheme.colors.secondary,
    showChevron: Boolean = false,
    destructive: Boolean = false,
    onClick: (() -> Unit)? = null,
    trailing: @Composable RowScope.() -> Unit = {},
) {
    val palette = SugarTheme.colors
    val rowMod = modifier
        .fillMaxWidth()
        .heightIn(min = 56.dp)
        .let { if (onClick != null) it.clickable(onClick = onClick) else it }
        .padding(horizontal = 16.dp, vertical = 11.dp)

    Row(
        modifier = rowMod,
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (sourceBrand != null) {
            Box(
                modifier = Modifier
                    .size(34.dp)
                    .clip(RoundedCornerShape(9.dp))
                    .background(palette.card),
                contentAlignment = Alignment.Center,
            ) {
                SourceBrandMark(source = sourceBrand, size = 24.dp)
            }
        } else if (icon != null) {
            Box(
                modifier = Modifier
                    .size(34.dp)
                    .clip(RoundedCornerShape(9.dp))
                    .background(palette.card),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = if (destructive) palette.dangerRed else palette.accent,
                    modifier = Modifier.size(18.dp),
                )
            }
        }

        Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(
                text = title,
                fontSize = 16.5.sp,
                color = if (destructive) palette.dangerRed else palette.text,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            if (!subtitle.isNullOrEmpty()) {
                Text(
                    text = subtitle,
                    fontSize = 13.sp,
                    color = subtitleColor,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }

        if (!value.isNullOrEmpty()) {
            Text(
                text = value,
                fontSize = 15.5.sp,
                color = valueColor,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }

        trailing()

        if (showChevron) {
            Icon(
                imageVector = Icons.AutoMirrored.Rounded.KeyboardArrowRight,
                contentDescription = null,
                tint = palette.secondary.copy(alpha = 0.6f),
                modifier = Modifier.size(18.dp),
            )
        }
    }
}

@Composable
fun SugarSwitch(
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    enabled: Boolean = true,
) {
    val palette = SugarTheme.colors
    Switch(
        checked = checked,
        onCheckedChange = onCheckedChange,
        enabled = enabled,
        colors = SwitchDefaults.colors(
            checkedThumbColor = Color.White,
            checkedTrackColor = palette.accent,
            uncheckedThumbColor = Color.White,
            uncheckedTrackColor = palette.border,
            uncheckedBorderColor = Color.Transparent,
        ),
    )
}

@Composable
fun SugarOptionCard(
    title: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    subtitle: String? = null,
    badge: String? = null,
    trailingLock: Boolean = false,
    enabled: Boolean = true,
    leading: @Composable BoxScope.() -> Unit,
) {
    val palette = SugarTheme.colors
    val bg by animateColorAsState(if (selected) palette.accentTint else palette.surface, tween(150), label = "optBg")
    val borderColor = if (selected) palette.accent else Color.Transparent

    Row(
        modifier = modifier
            .fillMaxWidth()
            .heightIn(min = 60.dp)
            .clip(RoundedCornerShape(18.dp))
            .background(bg)
            .border(2.dp, borderColor, RoundedCornerShape(18.dp))
            .clickable(enabled = enabled, onClick = onClick)
            .alpha(if (enabled) 1f else 0.45f)
            .padding(start = 10.dp, end = 14.dp, top = 10.dp, bottom = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(13.dp),
    ) {
        Box(
            modifier = Modifier
                .size(40.dp)
                .clip(RoundedCornerShape(12.dp))
                .background(palette.card),
            contentAlignment = Alignment.Center,
            content = leading,
        )

        Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(7.dp),
            ) {
                Text(
                    text = title,
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = palette.text,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                if (badge != null) {
                    Text(
                        text = badge,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = palette.accent,
                        modifier = Modifier
                            .clip(CircleShape)
                            .background(if (selected) palette.card else palette.accentTint)
                            .padding(horizontal = 7.dp, vertical = 2.dp),
                    )
                }
            }
            if (!subtitle.isNullOrEmpty()) {
                Text(
                    text = subtitle,
                    fontSize = 13.sp,
                    color = if (selected) palette.accent else palette.secondary,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }

        if (trailingLock) {
            Icon(
                imageVector = Icons.Rounded.Lock,
                contentDescription = "Protected",
                tint = palette.secondary,
                modifier = Modifier.size(16.dp),
            )
        }

        Box(
            modifier = Modifier
                .size(24.dp)
                .clip(CircleShape)
                .background(if (selected) palette.accent else palette.card)
                .border(2.dp, if (selected) palette.accent else palette.border, CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            if (selected) {
                Icon(
                    imageVector = Icons.Rounded.Check,
                    contentDescription = null,
                    tint = palette.buttonText,
                    modifier = Modifier.size(14.dp),
                )
            }
        }
    }
}

enum class StatusChipStyle { GREEN, AMBER, GREY }

@Composable
fun SugarStatusChip(
    text: String,
    style: StatusChipStyle = StatusChipStyle.GREEN,
    onClick: (() -> Unit)? = null,
) {
    val palette = SugarTheme.colors
    val (fg, bg) = when (style) {
        StatusChipStyle.GREEN -> palette.accent to palette.accentTint
        StatusChipStyle.AMBER -> palette.amberText to palette.warningTint
        StatusChipStyle.GREY -> palette.secondary to palette.surface
    }
    Row(
        modifier = Modifier
            .clip(CircleShape)
            .background(bg)
            .let { if (onClick != null) it.clickable(onClick = onClick) else it }
            .padding(horizontal = 12.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Box(modifier = Modifier.size(8.dp).clip(CircleShape).background(fg))
        Text(
            text = text,
            fontSize = 14.sp,
            fontWeight = FontWeight.Medium,
            color = fg,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
fun SugarStepper(
    valueText: String,
    canDecrease: Boolean,
    canIncrease: Boolean,
    onDecrease: () -> Unit,
    onIncrease: () -> Unit,
) {
    val palette = SugarTheme.colors
    Row(
        modifier = Modifier
            .clip(RoundedCornerShape(12.dp))
            .background(palette.card)
            .border(1.dp, palette.border, RoundedCornerShape(12.dp)),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            modifier = Modifier
                .size(38.dp, 36.dp)
                .clickable(enabled = canDecrease, onClick = onDecrease)
                .semantics { contentDescription = "Decrease" },
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                imageVector = Icons.Rounded.Remove,
                contentDescription = null,
                tint = if (canDecrease) palette.accent else palette.border,
                modifier = Modifier.size(18.dp),
            )
        }
        Text(
            text = valueText,
            fontSize = 15.5.sp,
            fontWeight = FontWeight.SemiBold,
            color = palette.text,
            textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(min = 52.dp).padding(horizontal = 4.dp),
        )
        Box(
            modifier = Modifier
                .size(38.dp, 36.dp)
                .clickable(enabled = canIncrease, onClick = onIncrease)
                .semantics { contentDescription = "Increase" },
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                imageVector = Icons.Rounded.Add,
                contentDescription = null,
                tint = if (canIncrease) palette.accent else palette.border,
                modifier = Modifier.size(18.dp),
            )
        }
    }
}

@Composable
fun <T> SugarSegmentedControl(
    options: List<Pair<T, String>>,
    selection: T,
    onSelect: (T) -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
) {
    val palette = SugarTheme.colors
    Row(
        modifier = modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(palette.segmentedTrack)
            .padding(3.dp)
            .alpha(if (enabled) 1f else 0.5f),
        horizontalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        for ((value, label) in options) {
            val active = selection == value
            Box(
                modifier = Modifier
                    .weight(1f)
                    .height(36.dp)
                    .let {
                        if (active) it.shadow(2.dp, RoundedCornerShape(9.dp)).clip(RoundedCornerShape(9.dp)).background(palette.card)
                        else it.clip(RoundedCornerShape(9.dp))
                    }
                    .clickable(enabled = enabled) { onSelect(value) },
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    text = label,
                    fontSize = 14.sp,
                    fontWeight = if (active) FontWeight.SemiBold else FontWeight.Medium,
                    color = if (active) palette.text else palette.secondary,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@Composable
fun <T> SugarChipPicker(
    options: List<Pair<T, String>>,
    selection: T,
    onSelect: (T) -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
) {
    val palette = SugarTheme.colors
    Row(
        modifier = modifier
            .fillMaxWidth()
            .horizontalScroll(rememberScrollState())
            .padding(vertical = 2.dp)
            .alpha(if (enabled) 1f else 0.5f),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        for ((value, label) in options) {
            val active = selection == value
            Box(
                modifier = Modifier
                    .height(40.dp)
                    .clip(CircleShape)
                    .background(if (active) palette.accentTint else palette.surface)
                    .border(if (active) 2.dp else 0.dp, if (active) palette.accent else Color.Transparent, CircleShape)
                    .clickable(enabled = enabled) { onSelect(value) }
                    .padding(horizontal = 16.dp),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    text = label,
                    fontSize = 15.sp,
                    fontWeight = if (active) FontWeight.SemiBold else FontWeight.Medium,
                    color = if (active) palette.accent else palette.text,
                )
            }
        }
    }
}

@Composable
fun SugarTextField(
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String,
    modifier: Modifier = Modifier,
    elevated: Boolean = false,
    keyboardType: KeyboardType = KeyboardType.Text,
    singleLine: Boolean = true,
    enabled: Boolean = true,
    keyboardActions: KeyboardActions = KeyboardActions.Default,
) {
    val palette = SugarTheme.colors
    val bg = if (elevated) palette.card else palette.input
    val border = if (elevated) palette.border.copy(alpha = 0.6f) else Color.Transparent
    Box(
        modifier = modifier
            .fillMaxWidth()
            .heightIn(min = 52.dp)
            .clip(RoundedCornerShape(14.dp))
            .background(bg)
            .border(1.dp, border, RoundedCornerShape(14.dp))
            .padding(horizontal = 16.dp, vertical = 14.dp),
        contentAlignment = Alignment.CenterStart,
    ) {
        if (value.isEmpty()) {
            Text(text = placeholder, fontSize = 16.sp, color = palette.secondary.copy(alpha = 0.75f))
        }
        BasicTextField(
            value = value,
            onValueChange = onValueChange,
            enabled = enabled,
            singleLine = singleLine,
            textStyle = TextStyle(fontSize = 16.sp, color = palette.text),
            cursorBrush = SolidColor(palette.accent),
            keyboardOptions = KeyboardOptions(keyboardType = keyboardType),
            keyboardActions = keyboardActions,
            modifier = Modifier.fillMaxWidth(),
        )
    }
}

@Composable
fun SugarPasswordField(
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String,
    modifier: Modifier = Modifier,
    isSavedOnClock: Boolean = false,
    elevated: Boolean = false,
    onClearSaved: (() -> Unit)? = null,
) {
    val palette = SugarTheme.colors
    var revealed by remember { mutableStateOf(false) }
    var editingSaved by remember { mutableStateOf(false) }
    val showingMask = isSavedOnClock && !editingSaved && value.isEmpty()
    val bg = if (elevated) palette.card else palette.input
    val border = if (elevated) palette.border.copy(alpha = 0.6f) else Color.Transparent

    Row(
        modifier = modifier
            .fillMaxWidth()
            .heightIn(min = 52.dp)
            .clip(RoundedCornerShape(14.dp))
            .background(bg)
            .border(1.dp, border, RoundedCornerShape(14.dp))
            .let { if (showingMask) it.clickable { editingSaved = true } else it }
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (showingMask) {
            Text(
                text = "••••••••••••",
                fontFamily = FontFamily.Monospace,
                fontSize = 16.sp,
                color = palette.text,
                maxLines = 1,
                modifier = Modifier.weight(1f),
            )
            Text(
                text = "Saved",
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
                color = palette.accent,
                modifier = Modifier
                    .clip(CircleShape)
                    .background(palette.accentTint)
                    .padding(horizontal = 8.dp, vertical = 3.dp),
            )
            Text(
                text = "Change",
                fontSize = 13.sp,
                fontWeight = FontWeight.SemiBold,
                color = palette.accent,
                modifier = Modifier.clickable { editingSaved = true }.padding(4.dp),
            )
            if (onClearSaved != null) {
                Text(
                    text = "Clear",
                    fontSize = 13.sp,
                    color = palette.secondary,
                    modifier = Modifier.clickable { onClearSaved() }.padding(4.dp),
                )
            }
        } else {
            Box(modifier = Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
                if (value.isEmpty()) {
                    Text(text = placeholder, fontSize = 16.sp, color = palette.secondary.copy(alpha = 0.75f))
                }
                BasicTextField(
                    value = value,
                    onValueChange = onValueChange,
                    singleLine = true,
                    textStyle = TextStyle(fontSize = 16.sp, color = palette.text),
                    cursorBrush = SolidColor(palette.accent),
                    visualTransformation = if (revealed) VisualTransformation.None else PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            IconButton(
                onClick = { revealed = !revealed },
                modifier = Modifier.size(32.dp),
            ) {
                Icon(
                    imageVector = if (revealed) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
                    contentDescription = if (revealed) "Hide password" else "Show password",
                    tint = palette.secondary,
                    modifier = Modifier.size(20.dp),
                )
            }
        }
    }
}

@Composable
fun HardwareButtonsDiagram(modifier: Modifier = Modifier) {
    val palette = SugarTheme.colors
    Row(
        modifier = modifier
            .clip(RoundedCornerShape(16.dp))
            .background(palette.ledBody)
            .padding(horizontal = 22.dp, vertical = 14.dp),
        horizontalArrangement = Arrangement.spacedBy(14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(modifier = Modifier.size(40.dp, 12.dp).clip(CircleShape).background(Color(0xFF39443E)))
        Box(
            modifier = Modifier
                .size(40.dp, 12.dp)
                .shadow(8.dp, CircleShape, ambientColor = palette.ledMint, spotColor = palette.ledMint)
                .clip(CircleShape)
                .background(palette.ledMint),
        )
        Box(modifier = Modifier.size(40.dp, 12.dp).clip(CircleShape).background(Color(0xFF39443E)))
    }
}

@Composable
fun NumberedStepRow(number: Int, text: String) {
    val palette = SugarTheme.colors
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(palette.surface)
            .padding(horizontal = 16.dp, vertical = 13.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Box(
            modifier = Modifier.size(28.dp).clip(CircleShape).background(palette.accent),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                text = number.toString(),
                fontSize = 14.sp,
                fontWeight = FontWeight.Bold,
                color = Color.White,
            )
        }
        Text(
            text = text,
            fontSize = 15.5.sp,
            fontWeight = FontWeight.Medium,
            color = palette.text,
            modifier = Modifier.weight(1f),
        )
    }
}

/**
 * Exact Canvas brand marks matching iOS `SourceBrandMark` (Dexcom 'd', Libre butterfly, Nightscout owl, Demo play).
 */
@Composable
fun SourceBrandMark(source: Int, size: Dp = 32.dp) {
    val palette = SugarTheme.colors
    val corner = size * 0.25f
    when (source) {
        1 -> {
            // Dexcom green rounded badge with white geometric lowercase 'd'
            Box(
                modifier = Modifier
                    .size(size)
                    .clip(RoundedCornerShape(corner))
                    .background(Color(0xFF58A618)),
            ) {
                Canvas(modifier = Modifier.fillMaxSize()) {
                    val w = this.size.width
                    val h = this.size.height
                    val stroke = Stroke(width = w * 0.115f, cap = StrokeCap.Round)
                    drawOval(
                        color = Color.White,
                        topLeft = Offset(w * 0.24f, h * 0.42f),
                        size = Size(w * 0.44f, h * 0.40f),
                        style = stroke,
                    )
                    drawLine(
                        color = Color.White,
                        start = Offset(w * 0.68f, h * 0.18f),
                        end = Offset(w * 0.68f, h * 0.80f),
                        strokeWidth = w * 0.115f,
                        cap = StrokeCap.Round,
                    )
                }
            }
        }
        3 -> {
            // FreeStyle Libre yellow badge with charcoal butterfly mark
            Box(
                modifier = Modifier
                    .size(size)
                    .clip(RoundedCornerShape(corner))
                    .background(Color(0xFFFFD200)),
            ) {
                Canvas(modifier = Modifier.fillMaxSize()) {
                    val w = this.size.width
                    val h = this.size.height
                    val ink = Color(0xFF1F2126)
                    val leftTop = Path().apply {
                        moveTo(w * 0.48f, h * 0.50f)
                        cubicTo(w * 0.38f, h * 0.24f, w * 0.24f, h * 0.22f, w * 0.20f, h * 0.26f)
                        cubicTo(w * 0.16f, h * 0.42f, w * 0.30f, h * 0.56f, w * 0.48f, h * 0.56f)
                        close()
                    }
                    val rightTop = Path().apply {
                        moveTo(w * 0.52f, h * 0.50f)
                        cubicTo(w * 0.62f, h * 0.24f, w * 0.76f, h * 0.22f, w * 0.80f, h * 0.26f)
                        cubicTo(w * 0.84f, h * 0.42f, w * 0.70f, h * 0.56f, w * 0.52f, h * 0.56f)
                        close()
                    }
                    val leftBot = Path().apply {
                        moveTo(w * 0.48f, h * 0.58f)
                        cubicTo(w * 0.34f, h * 0.60f, w * 0.26f, h * 0.68f, w * 0.28f, h * 0.76f)
                        cubicTo(w * 0.34f, h * 0.80f, w * 0.44f, h * 0.74f, w * 0.48f, h * 0.66f)
                        close()
                    }
                    val rightBot = Path().apply {
                        moveTo(w * 0.52f, h * 0.58f)
                        cubicTo(w * 0.66f, h * 0.60f, w * 0.74f, h * 0.68f, w * 0.72f, h * 0.76f)
                        cubicTo(w * 0.66f, h * 0.80f, w * 0.56f, h * 0.74f, w * 0.52f, h * 0.66f)
                        close()
                    }
                    drawPath(leftTop, ink)
                    drawPath(rightTop, ink)
                    drawPath(leftBot, ink)
                    drawPath(rightBot, ink)
                }
            }
        }
        0 -> {
            // Nightscout teal-green badge with owl silhouette
            Box(
                modifier = Modifier
                    .size(size)
                    .clip(RoundedCornerShape(corner))
                    .background(Color(0xFF1C8A7A)),
            ) {
                Canvas(modifier = Modifier.fillMaxSize()) {
                    val w = this.size.width
                    val h = this.size.height
                    drawRoundRect(
                        color = Color.White,
                        topLeft = Offset(w * 0.24f, h * 0.22f),
                        size = Size(w * 0.52f, h * 0.56f),
                        cornerRadius = CornerRadius(w * 0.24f, w * 0.24f),
                        style = Stroke(width = w * 0.08f),
                    )
                    drawOval(Color.White, Offset(w * 0.33f, h * 0.38f), Size(w * 0.13f, h * 0.13f))
                    drawOval(Color.White, Offset(w * 0.54f, h * 0.38f), Size(w * 0.13f, h * 0.13f))
                    val beak = Path().apply {
                        moveTo(w * 0.46f, h * 0.54f)
                        lineTo(w * 0.54f, h * 0.54f)
                        lineTo(w * 0.50f, h * 0.62f)
                        close()
                    }
                    drawPath(beak, Color.White)
                }
            }
        }
        else -> {
            Box(
                modifier = Modifier
                    .size(size)
                    .clip(RoundedCornerShape(corner))
                    .background(palette.accent.copy(alpha = 0.16f)),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    imageVector = Icons.Rounded.PlayArrow,
                    contentDescription = null,
                    tint = palette.accent,
                    modifier = Modifier.size(size * 0.55f),
                )
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SecretPasswordSheet(
    title: String,
    isSaved: Boolean,
    subtitle: String = "Saved on your clock. It’s never shown, even to you.",
    placeholder: String = "New password",
    onDismiss: () -> Unit,
    onSave: (String) -> Unit,
    onRemove: (() -> Unit)? = null,
) {
    val palette = SugarTheme.colors
    var editing by remember { mutableStateOf(!isSaved) }
    var newValue by remember { mutableStateOf("") }
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = sheetState,
        containerColor = palette.background,
        shape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 24.dp)
                .padding(bottom = 28.dp)
                .navigationBarsPadding(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Box(
                modifier = Modifier.size(64.dp).clip(CircleShape).background(palette.accentTint),
                contentAlignment = Alignment.Center,
            ) {
                Icon(Icons.Rounded.Lock, contentDescription = null, tint = palette.accent, modifier = Modifier.size(26.dp))
            }
            Text(
                text = title,
                fontSize = 24.sp,
                fontWeight = FontWeight.ExtraBold,
                color = palette.text,
                textAlign = TextAlign.Center,
            )
            Text(
                text = if (isSaved) subtitle else "Saved only on your clock.",
                fontSize = 15.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
            )

            if (editing || !isSaved) {
                SugarPasswordField(
                    value = newValue,
                    onValueChange = { newValue = it },
                    placeholder = placeholder,
                )
                SugarButton(
                    text = "Save new password",
                    enabled = newValue.isNotEmpty(),
                    onClick = {
                        onSave(newValue)
                        onDismiss()
                    },
                )
            } else {
                SugarButton(
                    text = "Replace password",
                    onClick = { editing = true },
                )
                if (onRemove != null) {
                    SugarButton(
                        text = "Remove saved password",
                        variant = SugarButtonVariant.DESTRUCTIVE_TERTIARY,
                        onClick = {
                            onRemove()
                            onDismiss()
                        },
                    )
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TextEditSheet(
    title: String,
    subtitle: String,
    placeholder: String,
    initialValue: String,
    onDismiss: () -> Unit,
    onSave: (String) -> Unit,
) {
    val palette = SugarTheme.colors
    var text by remember(initialValue) { mutableStateOf(initialValue) }
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = sheetState,
        containerColor = palette.background,
        shape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 24.dp)
                .padding(bottom = 28.dp)
                .navigationBarsPadding(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Text(title, fontSize = 24.sp, fontWeight = FontWeight.ExtraBold, color = palette.text, textAlign = TextAlign.Center)
            Text(subtitle, fontSize = 15.sp, color = palette.secondary, textAlign = TextAlign.Center)
            SugarTextField(value = text, onValueChange = { text = it }, placeholder = placeholder)
            SugarButton(
                text = "Save",
                onClick = {
                    onSave(text.trim())
                    onDismiss()
                },
            )
        }
    }
}
