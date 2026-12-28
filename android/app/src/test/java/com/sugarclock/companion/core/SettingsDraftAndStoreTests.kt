package com.sugarclock.companion.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.util.TimeZone

class SettingsDraftAndStoreTests {
    private val sampleFields = listOf(
        mapOf("key" to "brightness", "type" to "int", "min" to 1, "max" to 255),
        mapOf("key" to "use_mmol", "type" to "bool"),
        mapOf("key" to "glucose_enabled", "type" to "bool"),
        mapOf("key" to "alert_enabled", "type" to "bool"),
        mapOf("key" to "alert_mode", "type" to "int", "min" to 0, "max" to 2),
        mapOf("key" to "alert_low", "type" to "int", "min" to 20, "max" to 600),
        mapOf("key" to "alert_high", "type" to "int", "min" to 20, "max" to 600),
        mapOf("key" to "thresh_urgent_low", "type" to "int", "min" to 20, "max" to 600),
        mapOf("key" to "thresh_low", "type" to "int", "min" to 20, "max" to 600),
        mapOf("key" to "thresh_high", "type" to "int", "min" to 20, "max" to 600),
        mapOf("key" to "thresh_urgent_high", "type" to "int", "min" to 20, "max" to 600),
        mapOf("key" to "default_mode", "type" to "int", "min" to 0, "max" to 3),
        mapOf("key" to "time_display_enabled", "type" to "bool"),
        mapOf("key" to "ambient_enabled", "type" to "bool"),
        mapOf("key" to "dexcom_password", "type" to "secret", "max_length" to 63),
    )

    private val sampleSettings = mapOf<String, Any?>(
        "brightness" to 77,
        "use_mmol" to false,
        "glucose_enabled" to true,
        "alert_enabled" to true,
        "alert_mode" to 0,
        "alert_low" to 70,
        "alert_high" to 250,
        "thresh_urgent_low" to 55,
        "thresh_low" to 70,
        "thresh_high" to 180,
        "thresh_urgent_high" to 250,
        "default_mode" to 0,
        "time_display_enabled" to true,
        "ambient_enabled" to true,
        "dexcom_password_configured" to true,
    )

    @Test
    fun unitTogglePreservesOriginalMgdlThresholdsWithoutDirtyingThem() {
        var draft = SettingsDraft.from(sampleSettings, sampleFields)
        draft = draft.setBool(true, "use_mmol")
        assertEquals(setOf("use_mmol"), draft.changed)
        assertEquals("3.89", draft.text["alert_low"])
        val patch = draft.patch(sampleFields)
        assertEquals(mapOf("use_mmol" to true), patch)

        // Now explicitly edit alert_low in mmol/L -> rounds back to mg/dL integer
        draft = draft.setText("4.0", "alert_low")
        val patch2 = draft.patch(sampleFields)
        assertEquals(true, patch2["use_mmol"])
        assertEquals(72, patch2["alert_low"])
    }

    @Test
    fun disablingGlucoseCascadesAlertDisabledOnlyInPatch() {
        var draft = SettingsDraft.from(sampleSettings, sampleFields)
        draft = draft.setBool(false, "glucose_enabled")
        val patch = draft.patch(sampleFields)
        assertEquals(false, patch["glucose_enabled"])
        assertEquals(false, patch["alert_enabled"])

        // Undoing glucose off leaves alert_enabled untouched
        draft = draft.setBool(true, "glucose_enabled")
        assertTrue(draft.changed.isEmpty())
    }

    @Test
    fun conflictDetectionAndReconciliationAndDiscard() {
        var draft = SettingsDraft.from(sampleSettings, sampleFields)
        draft = draft.setText("120", "brightness")

        // Remote clock changed brightness to 99 -> conflict
        val remoteChanged = sampleSettings + ("brightness" to 99)
        try {
            draft.validatedPatch(remoteChanged, sampleFields)
            fail("Expected conflict")
        } catch (e: DraftError.Conflict) {
            assertEquals("brightness", e.key)
        }

        // Remote clock already has desired value 120 -> reconciled clean!
        val remoteMatches = sampleSettings + ("brightness" to 120)
        val (reconciled, matched) = draft.reconcileConfirmedValues(remoteMatches, sampleFields)
        assertEquals(setOf("brightness"), matched)
        assertTrue(reconciled.changed.isEmpty())

        // Discard individual change restores baseline
        val discarded = draft.discardChange("brightness", sampleSettings, sampleFields)
        assertTrue(discarded.changed.isEmpty())
        assertEquals("77", discarded.text["brightness"])
    }

    @Test
    fun confirmRetainsPostSubmitEdits() {
        val initial = SettingsDraft.from(sampleSettings, sampleFields)
        val submitted = initial.setText("120", "brightness")
        // User kept editing while save was in flight
        val current = submitted.setBool(false, "time_display_enabled")
        val readback = sampleSettings + ("brightness" to 120)
        val confirmed = current.confirm(submitted, readback, sampleFields)
        assertEquals(setOf("time_display_enabled"), confirmed.changed)
        assertEquals("120", confirmed.text["brightness"])
        assertEquals(false, confirmed.booleans["time_display_enabled"])
    }

    @Test
    fun localSettingsStoreRedactsSecretsAndValidatesEnvelope() {
        val store = MemoryLocalSettingsStore()
        val withSecret = sampleSettings + ("dexcom_password" to "should-never-persist")
        val draft = SettingsDraft.from(sampleSettings, sampleFields)
            .setSecretAction(1, "dexcom_password")
            .setText("new-secret", "dexcom_password")
        val snap = LocalSettingsSnapshot.create(withSecret, sampleFields, draft, 1_700_000_000_000L)
        store.save(snap, "AABBCCDDEEFF")

        val restored = store.load("AABBCCDDEEFF")!!
        // Raw secret in settings must be stripped; only configured flag kept
        assertFalse(restored.settings().containsKey("dexcom_password"))
        assertEquals(true, restored.settings()["dexcom_password_configured"])
        // Pending explicit replacement secret survives inside draft
        assertEquals("new-secret", restored.draft.text["dexcom_password"])

        // Invalid clock ID rejected
        try {
            store.load("bad id / path")
            fail("Expected invalidData")
        } catch (_: LocalSettingsStoreError.InvalidData) {}
    }

    @Test
    fun timeZonesAndNearbyNetworksAndFeedback() {
        assertEquals("Eastern · New York", ClockTimeZone.matching("EST5EDT,M3.2.0,M11.1.0")?.name)
        assertEquals("Eastern · New York", ClockTimeZone.matching("EST+5EDT,M3.2.0/02:00,M11.1.0/2")?.name)
        assertEquals("EST5EDT,M3.2.0,M11.1.0", ClockTimeZone.forPhoneTimeZone(TimeZone.getTimeZone("America/New_York"))?.posix)
        assertEquals("JST-9", ClockTimeZone.forPhoneTimeZone(TimeZone.getTimeZone("Asia/Tokyo"))?.posix)

        val sorted = NearbyNetwork.sorted(
            listOf(
                mapOf("ssid" to "Weak", "rssi" to -80, "auth" to 3, "enterprise" to false),
                mapOf("ssid" to "Home", "rssi" to -50, "auth" to 3, "enterprise" to false),
                mapOf("ssid" to "Home", "rssi" to -70, "auth" to 3, "enterprise" to false),
                mapOf("ssid" to "Open", "rssi" to -65, "auth" to 0, "enterprise" to false),
            )
        )
        assertEquals(listOf("Home", "Open", "Weak"), sorted.map { it.ssid })
        assertEquals("Strong signal", sorted[0].signal)
        assertTrue(sorted[1].open)

        val fb = SettingsFeedback.resolve(
            phase = SavePhase.Saved(1000L),
            nowMs = 3000L,
            storage = "",
            update = "",
            message = "",
            updating = false,
            loaded = true,
            ready = true,
            syncing = false,
            includesConnection = true,
        )
        assertNotNull(fb)
        assertEquals("Updated on clock", fb!!.title)
        assertFalse(fb.attention)
    }
}
