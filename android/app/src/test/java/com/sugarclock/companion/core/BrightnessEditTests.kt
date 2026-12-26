package com.sugarclock.companion.core

import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.roundToInt

class BrightnessEditTests {
    private val first = SavedClock("ABCDEF123456", "peripheral1", "Room")
    private val second = SavedClock("ABCDEF123457", "peripheral2", "Desk")
    private val records = MemoryLocalSettingsStore()
    private var saves = 0
    private var locked = false
    private val store = object : LocalSettingsStore by records {
        override fun save(snapshot: LocalSettingsSnapshot, clockId: String) {
            saves++
            if (locked) throw LocalSettingsStoreError.Unavailable()
            records.save(snapshot, clockId)
        }
    }

    private fun TestScope.coordinator(vararg clocks: SavedClock = arrayOf(first)): ClockCoordinator {
        val prefs = MemoryPreferencesStore()
        prefs.putString("clocks.v1", JsonCodec.encodeSortedList(clocks.map { it.toMap() }))
        for (clock in clocks) {
            records.save(
                LocalSettingsSnapshot.create(
                    settings = mapOf("brightness" to 13, "auto_brightness" to false),
                    fields = listOf(
                        mapOf("key" to "brightness", "type" to "int", "min" to 1, "max" to 255),
                        mapOf("key" to "auto_brightness", "type" to "bool"),
                    ),
                ),
                clock.id,
            )
        }
        return ClockCoordinator(
            transport = StubConnectionTransport(),
            localNetwork = null,
            preferences = prefs,
            localSettingsStore = store,
            scope = backgroundScope,
        )
    }

    @Test
    fun dragPublishesEveryValueAndPersistsOnlyTheLast() = runTest {
        val c = coordinator()
        val slider = c.BrightnessEdit(c.state.value)
        for (pct in 6..100) {
            val raw = (pct / 100.0 * 255.0).roundToInt()
            slider.change(raw)
            assertEquals(raw, c.state.value.draftInt("brightness", 0))
            assertEquals(1, c.state.value.pendingChangeCount)
        }
        assertEquals(0, saves)
        slider.finish()
        slider.finish()
        slider.dispose()
        assertEquals(1, saves)
        assertEquals("255", records.load(first.id)!!.draft.text["brightness"])
    }

    @Test
    fun tapsAndCancelledDragsKeepLastValueAndSkipRepeatedValues() = runTest {
        val c = coordinator()
        val slider = c.BrightnessEdit(c.state.value)
        slider.finish() // Cancel before movement.
        slider.change(13)
        slider.finish()
        assertEquals(0, saves)
        slider.change(94)
        slider.finish() // Material tap or setProgress.
        slider.change(94)
        slider.finish()
        assertEquals(1, saves)
        slider.change(120)
        slider.change(140)
        slider.finish() // Material also ends the gesture on drag cancellation.
        assertEquals(2, saves)
        assertEquals("140", records.load(first.id)!!.draft.text["brightness"])
    }

    @Test
    fun otherEditsSaveImmediatelyAndAreNeverReplayedOrLost() = runTest {
        val c = coordinator()
        val slider = c.BrightnessEdit(c.state.value)
        slider.change(85)
        c.updateDraftBool(true, "auto_brightness")
        assertEquals(1, saves)
        assertEquals("85", records.load(first.id)!!.draft.text["brightness"])
        slider.change(90)
        slider.finish()
        assertEquals(true, records.load(first.id)!!.draft.booleans["auto_brightness"])
        slider.change(101)
        c.updateDraftText("42", "brightness")
        slider.finish()
        assertEquals(3, saves)
        assertEquals("42", records.load(first.id)!!.draft.text["brightness"])
        slider.change(111)
        c.discardSettingsChanges()
        slider.finish()
        assertEquals(4, saves)
        assertTrue(records.load(first.id)!!.draft.changed.isEmpty())
    }

    @Test
    fun backgroundAndDisposalFlushOnceAndInvalidateOldCallbacks() = runTest {
        val c = coordinator()
        val original = c.state.value
        val slider = c.BrightnessEdit(original)
        slider.change(25)
        c.suspend()
        assertEquals("25", records.load(first.id)!!.draft.text["brightness"])
        slider.change(32)
        val stopped = c.state.value
        c.resume()
        c.BrightnessEdit(stopped).change(45)
        slider.change(51)
        c.BrightnessEdit(original).change(52)
        slider.finish()
        assertEquals(25, c.state.value.draftInt("brightness", 0))
        val next = c.BrightnessEdit(c.state.value)
        next.change(120)
        slider.dispose()
        assertEquals(1, saves)
        next.dispose()
        next.change(90)
        next.finish()
        assertEquals(2, saves)
        assertEquals(120, c.state.value.draftInt("brightness", 0))
        assertEquals("120", records.load(first.id)!!.draft.text["brightness"])
    }

    @Test
    fun switchingAwayAndBackCannotRetargetAnOldGesture() = runTest {
        val c = coordinator(first, second)
        c.connect(first.peripheral)
        val old = c.state.value
        val slider = c.BrightnessEdit(old)
        slider.change(25)
        c.connect(second.peripheral)
        slider.change(90)
        slider.finish()
        assertEquals("25", records.load(first.id)!!.draft.text["brightness"])
        assertEquals(13, c.state.value.draftInt("brightness", 0))
        c.connect(first.peripheral)
        c.BrightnessEdit(old).change(30)
        slider.change(60)
        assertEquals(25, c.state.value.draftInt("brightness", 0))
        assertEquals(1, saves)
    }

    @Test
    fun failedSaveBlocksSwitchAndSameValueCanRetry() = runTest {
        val c = coordinator(first, second)
        c.connect(first.peripheral)
        val slider = c.BrightnessEdit(c.state.value)
        slider.change(101)
        locked = true
        c.connect(second.peripheral)
        assertTrue(c.state.value.localPersistenceFailed)
        assertEquals(first.id, c.state.value.selected?.id)
        locked = false
        slider.change(101)
        slider.finish()
        assertFalse(c.state.value.localPersistenceFailed)
        assertEquals("101", records.load(first.id)!!.draft.text["brightness"])
    }

    @Test
    fun addingAnotherClockRequiresTheFinalWriteToSucceed() = runTest {
        val c = coordinator()
        val slider = c.BrightnessEdit(c.state.value)
        slider.change(74)
        locked = true
        assertFalse(c.prepareToAddClock())
        assertEquals(first.id, c.state.value.selected?.id)
        locked = false
        slider.change(74)
        slider.finish()
        assertTrue(c.prepareToAddClock())
        assertNull(c.state.value.selected)
        assertEquals("74", records.load(first.id)!!.draft.text["brightness"])
    }

    @Test
    fun unavailableSettingsRejectChangesFromAnOldScreen() = runTest {
        val c = coordinator()
        val original = c.state.value
        val slider = c.BrightnessEdit(original)
        for (unavailable in listOf(
            original.copy(localRestoreFailed = true),
            original.copy(fields = emptyList()),
            original.copy(fields = original.fields.filterNot { it["key"] == "brightness" }),
            original.copy(selected = null),
        )) {
            c.applyPreviewState { unavailable }
            slider.change(44)
            slider.finish()
            assertEquals(13, c.state.value.draftInt("brightness", 0))
        }
        assertEquals(0, saves)
    }

    @Test
    fun removalCannotRecreateDeletedSettings() = runTest {
        val c = coordinator()
        val slider = c.BrightnessEdit(c.state.value)
        slider.change(100)
        c.remove(first)
        slider.dispose()
        assertEquals(0, saves)
        assertNull(records.load(first.id))
    }
}
