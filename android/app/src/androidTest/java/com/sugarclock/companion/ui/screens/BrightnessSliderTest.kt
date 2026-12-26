package com.sugarclock.companion.ui.screens

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.click
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performKeyInput
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.requestFocus
import androidx.compose.ui.unit.LayoutDirection
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.sugarclock.companion.core.AndroidBluetoothTransport
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.core.JsonCodec
import com.sugarclock.companion.core.LocalSettingsSnapshot
import com.sugarclock.companion.core.LocalSettingsStore
import com.sugarclock.companion.core.MemoryLocalSettingsStore
import com.sugarclock.companion.core.MemoryPreferencesStore
import com.sugarclock.companion.core.SavedClock
import com.sugarclock.companion.ui.components.SugarClockTheme
import kotlinx.coroutines.cancel
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import kotlin.math.roundToInt

@RunWith(AndroidJUnit4::class)
class BrightnessSliderTest {
    @get:Rule val compose = createComposeRule()

    private val clock = SavedClock("ABCDEF123456", "offline", "Room")
    private val records = MemoryLocalSettingsStore()
    private var saves = 0
    private lateinit var coordinator: ClockCoordinator
    private val slider get() = compose.onNode(SemanticsMatcher.keyIsDefined(SemanticsActions.SetProgress))
    private val raw get() = coordinator.state.value.draftInt("brightness", 0)

    private fun showSlider(rawEditor: Boolean = false) {
        val prefs = MemoryPreferencesStore()
        prefs.putString("clocks.v1", JsonCodec.encodeSortedList(listOf(clock.toMap())))
        records.save(
            LocalSettingsSnapshot.create(
                settings = mapOf("brightness" to 13),
                fields = listOf(mapOf("key" to "brightness", "type" to "int", "min" to 1, "max" to 255)),
            ),
            clock.id,
        )
        coordinator = ClockCoordinator(
            transport = AndroidBluetoothTransport(null, enableRadio = false),
            localNetwork = null,
            preferences = prefs,
            localSettingsStore = object : LocalSettingsStore by records {
                override fun save(snapshot: LocalSettingsSnapshot, clockId: String) {
                    saves++
                    records.save(snapshot, clockId)
                }
            },
        )
        compose.setContent {
            val state by coordinator.state.collectAsState()
            CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Ltr) {
                SugarClockTheme {
                    if (rawEditor) {
                        SettingEditorScreen(coordinator, state, "brightness", onBack = {})
                    } else {
                        DisplaySettingsScreen(coordinator, state, onBack = {})
                    }
                }
            }
        }
        slider.assertIsDisplayed()
    }

    @After
    fun cleanup() {
        if (::coordinator.isInitialized) coordinator.scope.cancel()
    }

    // Check while the screen is still mounted, before disposal could mask a missed finish.
    private fun assertSavedOnce(expected: Int? = null) = compose.runOnIdle {
        assertTrue(raw > 13)
        if (expected != null) assertEquals(expected, raw)
        assertEquals(1, saves)
        assertEquals(raw.toString(), records.load(clock.id)!!.draft.text["brightness"])
    }

    @Test
    fun dragUpdatesPercentageBeforeSavingOnRelease() {
        showSlider()
        slider.performTouchInput {
            down(percentOffset(0.05f, 0.5f))
            moveTo(center)
        }
        val middle = compose.runOnIdle {
            assertEquals(0, saves)
            assertTrue(raw > 13)
            raw
        }
        compose.onNodeWithText("${(middle / 255.0 * 100).roundToInt()}%").assertIsDisplayed()
        slider.performTouchInput { moveTo(percentOffset(0.9f, 0.5f)) }
        val last = compose.runOnIdle {
            assertTrue(raw > middle)
            assertEquals(0, saves)
            raw
        }
        slider.performTouchInput { up() }
        assertSavedOnce(last)
    }

    @Test
    fun tapSavesWithoutDragging() {
        showSlider()
        slider.performTouchInput { click(center) }
        assertSavedOnce()
    }

    @Test
    fun accessibilityProgressSavesRawEditorValue() {
        showSlider(rawEditor = true)
        slider.performSemanticsAction(SemanticsActions.SetProgress) { it(153f) }
        compose.onNodeWithText("153").assertIsDisplayed()
        assertSavedOnce(153)
    }

    @Test
    fun cancelledDragKeepsTheLastPreview() {
        showSlider()
        slider.performTouchInput {
            down(percentOffset(0.05f, 0.5f))
            moveTo(center)
            moveTo(percentOffset(0.75f, 0.5f))
        }
        val preview = compose.runOnIdle {
            assertEquals(0, saves)
            raw
        }
        slider.performTouchInput { cancel() }
        assertSavedOnce(preview)
    }

    @Test
    @OptIn(ExperimentalTestApi::class)
    fun keyboardSavesOnKeyUp() {
        showSlider(rawEditor = true)
        slider.requestFocus()
        slider.performKeyInput { keyDown(Key.DirectionRight) }
        val preview = compose.runOnIdle {
            assertTrue(raw > 13)
            assertEquals(0, saves)
            raw
        }
        slider.performKeyInput { keyUp(Key.DirectionRight) }
        assertSavedOnce(preview)
    }
}
