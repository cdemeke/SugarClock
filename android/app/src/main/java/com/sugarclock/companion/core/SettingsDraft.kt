package com.sugarclock.companion.core

import java.util.Calendar
import java.util.Locale
import java.util.TimeZone
import kotlin.math.abs
import kotlin.math.round
import kotlin.math.roundToInt

sealed class DraftError(override val message: String) : Exception(message) {
    data class Invalid(val key: String) :
        DraftError("Check ${key.replace('_', ' ')} and its allowed range or length.")

    data class Unsupported(val key: String) :
        DraftError("The clock no longer supports the edited ${key.replace('_', ' ')} setting. Review or discard the change before updating.")

    data class Conflict(val key: String) :
        DraftError("${key.replace('_', ' ').replaceFirstChar { it.uppercase(Locale.US) }} changed on the clock. Review its current value before updating.")
}

/**
 * Editor state is independent of view rendering. Only explicit user changes
 * enter a patch; displaying converted thresholds never changes saved integers.
 */
data class SettingsDraft(
    val text: Map<String, String> = emptyMap(),
    val booleans: Map<String, Boolean> = emptyMap(),
    val secrets: Map<String, Int> = emptyMap(),
    val changed: Set<String> = emptySet(),
    internal val initialText: Map<String, String> = emptyMap(),
    internal val initialBool: Map<String, Boolean> = emptyMap(),
    internal val secretKeys: Set<String> = emptySet(),
    internal val originalThresholds: Map<String, Int> = emptyMap(),
    internal val fieldTypes: Map<String, String> = emptyMap(),
    internal val initialSecretConfigured: Map<String, Boolean> = emptyMap(),
    internal val usesMMOL: Boolean = false,
) {
    fun mmol(key: String): Boolean = usesMMOL && isThreshold(key)

    fun setText(value: String, key: String): SettingsDraft {
        val nextText = text.toMutableMap().apply { put(key, value) }
        val dirty = if (key in secretKeys) (secrets[key] ?: 0) != 0 else value != initialText[key]
        val nextChanged = if (dirty) changed + key else changed - key
        return copy(text = nextText, changed = nextChanged)
    }

    fun setBool(value: Boolean, key: String): SettingsDraft {
        var nextText = text.toMutableMap()
        var nextInitialText = initialText.toMutableMap()
        var nextChanged = changed.toMutableSet()
        var nextUsesMMOL = usesMMOL

        if (key == "use_mmol" && value != usesMMOL) {
            for ((threshold, original) in originalThresholds) {
                val edited = (nextText[threshold] ?: "").replace(',', '.').toDoubleOrNull()
                val mgdl = if (threshold in nextChanged) {
                    edited?.let { if (usesMMOL) round(it * 18.0) else it }
                } else {
                    original.toDouble()
                }
                nextInitialText[threshold] = if (value) {
                    String.format(Locale.US, "%.2f", original.toDouble() / 18.0)
                } else {
                    original.toString()
                }
                if (mgdl != null && mgdl.isFinite()) {
                    val formatted = if (value) {
                        String.format(Locale.US, "%.2f", mgdl / 18.0)
                    } else {
                        String.format(Locale.US, "%.0f", mgdl)
                    }
                    nextText[threshold] = formatted
                    if (formatted != nextInitialText[threshold]) {
                        nextChanged.add(threshold)
                    } else {
                        nextChanged.remove(threshold)
                    }
                }
            }
            nextUsesMMOL = value
        }

        val nextBooleans = booleans.toMutableMap().apply { put(key, value) }
        if (value != initialBool[key]) nextChanged.add(key) else nextChanged.remove(key)
        return copy(
            text = nextText,
            booleans = nextBooleans,
            changed = nextChanged,
            initialText = nextInitialText,
            usesMMOL = nextUsesMMOL,
        )
    }

    fun setSecretAction(value: Int, key: String): SettingsDraft {
        val nextSecrets = secrets.toMutableMap().apply { put(key, value) }
        val nextChanged = if (value != 0) changed + key else changed - key
        val nextText = if (value != 1) text - key else text
        return copy(text = nextText, secrets = nextSecrets, changed = nextChanged)
    }

    fun redactSubmittedSecret(key: String): SettingsDraft {
        if (key !in secretKeys) return this
        return copy(text = text - key)
    }

    fun discardChange(
        key: String,
        settings: Map<String, Any?>,
        fields: List<Map<String, Any?>>,
    ): SettingsDraft {
        var current = this
        if (key == "use_mmol") {
            current = current.setBool(settings[key].asBoolOrNull() ?: current.usesMMOL, "use_mmol")
        }
        val nextText = current.text.toMutableMap().apply { remove(key) }
        val nextBooleans = current.booleans.toMutableMap().apply { remove(key) }
        val nextSecrets = current.secrets.toMutableMap().apply { remove(key) }
        val nextInitialText = current.initialText.toMutableMap().apply { remove(key) }
        val nextInitialBool = current.initialBool.toMutableMap().apply { remove(key) }
        val nextOriginalThresholds = current.originalThresholds.toMutableMap().apply { remove(key) }
        val nextInitialSecretConfigured = current.initialSecretConfigured.toMutableMap().apply { remove(key) }
        val nextSecretKeys = current.secretKeys.toMutableSet().apply { remove(key) }
        val nextFieldTypes = current.fieldTypes.toMutableMap().apply { remove(key) }
        val nextChanged = current.changed.toMutableSet().apply { remove(key) }

        val field = fields.firstOrNull { it["key"] == key }
        val type = field?.get("type") as? String
        if (type != null && type in setOf("secret", "bool", "int", "text", "string")) {
            nextFieldTypes[key] = type
            when (type) {
                "secret" -> {
                    nextSecretKeys.add(key)
                    nextInitialSecretConfigured[key] = settings["${key}_configured"].asBoolOrNull() ?: false
                }
                "bool" -> {
                    val v = settings[key].asBoolOrNull() ?: false
                    nextBooleans[key] = v
                    nextInitialBool[key] = v
                }
                else -> {
                    val number = settings[key].asIntOrNull()
                    if (isThreshold(key) && number != null) {
                        nextOriginalThresholds[key] = number
                        nextText[key] = if (current.usesMMOL) {
                            String.format(Locale.US, "%.2f", number.toDouble() / 18.0)
                        } else {
                            number.toString()
                        }
                    } else {
                        nextText[key] = settings[key]?.toString() ?: ""
                    }
                    nextInitialText[key] = nextText[key] ?: ""
                }
            }
        }
        return current.copy(
            text = nextText,
            booleans = nextBooleans,
            secrets = nextSecrets,
            changed = nextChanged,
            initialText = nextInitialText,
            initialBool = nextInitialBool,
            secretKeys = nextSecretKeys,
            originalThresholds = nextOriginalThresholds,
            fieldTypes = nextFieldTypes,
            initialSecretConfigured = nextInitialSecretConfigured,
        )
    }

    fun confirm(
        submitted: SettingsDraft,
        settings: Map<String, Any?>,
        fields: List<Map<String, Any?>>,
    ): SettingsDraft {
        var confirmed = from(settings, fields)
        if (booleans["use_mmol"] != submitted.booleans["use_mmol"]) {
            booleans["use_mmol"]?.let { confirmed = confirmed.setBool(it, "use_mmol") }
        }
        for (field in fields) {
            val key = field["key"] as? String ?: continue
            if (key in secretKeys) {
                if (secrets[key] != submitted.secrets[key] || text[key] != submitted.text[key]) {
                    confirmed = confirmed.setSecretAction(secrets[key] ?: 0, key)
                    text[key]?.let { confirmed = confirmed.setText(it, key) }
                }
            } else if (field["type"] == "bool") {
                if (key != "use_mmol" && booleans[key] != submitted.booleans[key]) {
                    booleans[key]?.let { confirmed = confirmed.setBool(it, key) }
                }
            } else {
                val value = text[key] ?: continue
                val currentMgdl = if (isThreshold(key)) thresholdMGDL(key) else null
                val sentMgdl = if (isThreshold(key)) submitted.thresholdMGDL(key) else null
                if (isThreshold(key) && currentMgdl != null && sentMgdl != null) {
                    if (currentMgdl != sentMgdl) {
                        val display = when {
                            usesMMOL == confirmed.usesMMOL -> value
                            confirmed.usesMMOL -> String.format(Locale.US, "%.2f", currentMgdl / 18.0)
                            else -> String.format(Locale.US, "%.0f", currentMgdl)
                        }
                        confirmed = confirmed.setText(display, key)
                    }
                } else if (value != submitted.text[key]) {
                    confirmed = confirmed.setText(value, key)
                }
            }
        }
        return confirmed
    }

    private fun thresholdMGDL(key: String): Double? {
        if (key !in changed) originalThresholds[key]?.let { return it.toDouble() }
        val n = (text[key] ?: "").replace(',', '.').toDoubleOrNull()?.takeIf { it.isFinite() } ?: return null
        return if (usesMMOL) round(n * 18.0) else n
    }

    fun patch(fields: List<Map<String, Any?>>): Map<String, Any?> {
        validateChangedSchema(fields)
        val result = LinkedHashMap<String, Any?>()
        for (field in fields) {
            val key = field["key"] as? String ?: continue
            if (key !in changed) continue
            when (field["type"] as? String) {
                "secret" -> {
                    val action = secrets[key] ?: 0
                    if (action !in setOf(1, 2)) throw DraftError.Invalid(key)
                    if (action == 2) {
                        result[key] = null
                    } else {
                        val value = text[key] ?: ""
                        val maxLen = field["max_length"].asIntOrNull() ?: Int.MAX_VALUE
                        if (value.toByteArray(Charsets.UTF_8).size > maxLen) throw DraftError.Invalid(key)
                        result[key] = value
                    }
                }
                "bool" -> result[key] = booleans[key] ?: false
                "int" -> {
                    val n = (text[key] ?: "").replace(',', '.').toDoubleOrNull()?.takeIf { it.isFinite() }
                        ?: throw DraftError.Invalid(key)
                    val value = if (mmol(key)) round(n * 18.0) else n
                    val min = (field["min"].asIntOrNull() ?: Int.MIN_VALUE).toDouble()
                    val max = (field["max"].asIntOrNull() ?: Int.MAX_VALUE).toDouble()
                    if (round(value) != value || value < min || value > max) throw DraftError.Invalid(key)
                    result[key] = value.toInt()
                }
                else -> {
                    val value = text[key] ?: ""
                    val maxLen = field["max_length"].asIntOrNull() ?: Int.MAX_VALUE
                    if (value.toByteArray(Charsets.UTF_8).size > maxLen) throw DraftError.Invalid(key)
                    result[key] = value
                }
            }
        }
        if (result["glucose_enabled"] == false && fields.any { it["key"] == "alert_enabled" }) {
            result["alert_enabled"] = false
        }
        return result
    }

    fun reconcileConfirmedValues(
        settings: Map<String, Any?>,
        fields: List<Map<String, Any?>>,
    ): Pair<SettingsDraft, Set<String>> {
        val original = this
        val matched = LinkedHashSet<String>()

        fun sameValue(current: Any?, desired: Any?, key: String): Boolean {
            if (key in original.secretKeys || current == null) return false
            return when (original.fieldTypes[key]) {
                "bool" -> current.asBoolOrNull() == desired.asBoolOrNull()
                "int" -> current.asDoubleOrNull() == desired.asDoubleOrNull()
                "text", "string" -> (current as? String) == (desired as? String)
                else -> false
            }
        }

        for (key in original.changed) {
            if (key in original.secretKeys) continue
            val isolated = original.copy(changed = setOf(key))
            val requested = runCatching { isolated.validatedPatch(settings, fields) }.getOrNull() ?: continue
            if (requested.isEmpty()) continue
            val matches = requested.all { (k, v) -> sameValue(settings[k], v, k) }
            val preservesOtherIntent = requested.all { (dependent, value) ->
                if (dependent == key || dependent !in original.changed) return@all true
                val other = original.copy(changed = setOf(dependent))
                val desired = runCatching { other.patch(fields)[dependent] }.getOrNull() ?: return@all false
                sameValue(desired, value, dependent)
            }
            if (matches && preservesOtherIntent) matched.add(key)
        }

        var next = this
        for (key in matched) {
            next = next.discardChange(key, settings, fields)
        }
        if (next.changed.isEmpty()) next = from(settings, fields)
        return next to matched
    }

    private fun validateChangedSchema(fields: List<Map<String, Any?>>) {
        val seen = HashSet<String>()
        val supported = HashMap<String, String>()
        for (field in fields) {
            val key = field["key"] as? String ?: continue
            if (!seen.add(key)) throw DraftError.Unsupported(key)
            supported[key] = field["type"] as? String ?: "text"
        }
        for (key in changed) {
            val current = supported[key]
            val original = fieldTypes[key]
            if (current == null || original == null || current != original ||
                current !in setOf("secret", "bool", "int", "text", "string")
            ) {
                throw DraftError.Unsupported(key)
            }
        }
    }

    fun validatedPatch(
        settings: Map<String, Any?>,
        fields: List<Map<String, Any?>>,
    ): Map<String, Any?> {
        val result = patch(fields).toMutableMap()
        val candidate = LinkedHashMap(settings).apply { putAll(result) }
        val mode = candidate["default_mode"].asIntOrNull()
        val unavailableMode = (mode == 1 && candidate["time_display_enabled"] == false) ||
            (mode == 3 && candidate["ambient_enabled"] == false)
        if (unavailableMode) {
            if ("default_mode" in changed) throw DraftError.Invalid("default_mode")
            if (fieldTypes["default_mode"] != null) {
                result["default_mode"] = 0
                candidate["default_mode"] = 0
            }
        }
        val thresholdKeys = listOf("thresh_urgent_low", "thresh_low", "thresh_high", "thresh_urgent_high")
        val thresholds = thresholdKeys.mapNotNull { candidate[it].asIntOrNull() }
        if (thresholds.size == 4 && !(thresholds[0] <= thresholds[1] && thresholds[1] < thresholds[2] && thresholds[2] <= thresholds[3])) {
            throw DraftError.Invalid("glucose_threshold_order")
        }
        val alertMode = candidate["alert_mode"].asIntOrNull() ?: 0
        val low = candidate["alert_low"].asIntOrNull()
        val high = candidate["alert_high"].asIntOrNull()
        if (alertMode == 0 && low != null && high != null && low >= high) {
            throw DraftError.Invalid("alert_threshold_order")
        }
        for ((key, desired) in result) {
            val current = settings[key]
            val unchanged: Boolean
            val alreadyDesired: Boolean
            when (fieldTypes[key]) {
                "secret" -> {
                    val configured = settings["${key}_configured"].asBoolOrNull() ?: false
                    unchanged = configured == (initialSecretConfigured[key] ?: false)
                    alreadyDesired = false
                }
                "bool" -> {
                    unchanged = current.asBoolOrNull() == initialBool[key]
                    alreadyDesired = current.asBoolOrNull() == desired.asBoolOrNull()
                }
                "int" -> {
                    val initial = originalThresholds[key]?.toDouble() ?: initialText[key]?.toDoubleOrNull()
                    unchanged = current.asDoubleOrNull() == initial
                    alreadyDesired = current.asDoubleOrNull() == desired.asDoubleOrNull()
                }
                else -> {
                    unchanged = (current as? String) == initialText[key]
                    alreadyDesired = (current as? String) == (desired as? String)
                }
            }
            if (!unchanged && !alreadyDesired) throw DraftError.Conflict(key)
        }
        return result
    }

    fun rebasedKeepingEdits(
        settings: Map<String, Any?>,
        fields: List<Map<String, Any?>>,
    ): SettingsDraft {
        validateChangedSchema(fields)
        var next = from(settings, fields)
        if ("use_mmol" in changed) {
            booleans["use_mmol"]?.let { next = next.setBool(it, "use_mmol") }
        }
        for (key in changed) {
            if (key == "use_mmol") continue
            if (key in secretKeys) {
                next = next.setSecretAction(secrets[key] ?: 0, key)
                if (secrets[key] == 1) {
                    text[key]?.let { next = next.setText(it, key) }
                }
            } else if (fieldTypes[key] == "bool") {
                booleans[key]?.let { next = next.setBool(it, key) }
            } else {
                val value = text[key] ?: continue
                if (isThreshold(key) && usesMMOL != next.usesMMOL) {
                    val mgdl = thresholdMGDL(key)
                    if (mgdl != null) {
                        val formatted = if (next.usesMMOL) {
                            String.format(Locale.US, "%.2f", mgdl / 18.0)
                        } else {
                            String.format(Locale.US, "%.0f", mgdl)
                        }
                        next = next.setText(formatted, key)
                    } else {
                        next = next.setText(value, key)
                    }
                } else {
                    next = next.setText(value, key)
                }
            }
        }
        return next
    }

    fun validateForStorage() {
        val dictionaries = listOf(text, initialText)
        val allKeys = text.keys + initialText.keys + booleans.keys + initialBool.keys + secrets.keys + changed
        val ok = fieldTypes.size <= 192 &&
            changed.size <= 192 &&
            secretKeys.size <= 192 &&
            dictionaries.all { dict ->
                dict.size <= 192 && dict.all { (k, v) ->
                    k.toByteArray(Charsets.UTF_8).size <= 96 && v.toByteArray(Charsets.UTF_8).size <= 8192
                }
            } &&
            booleans.size <= 192 &&
            initialBool.size <= 192 &&
            secrets.size <= 192 &&
            originalThresholds.size <= 192 &&
            initialSecretConfigured.size <= 192 &&
            fieldTypes.keys.containsAll(allKeys) &&
            secrets.values.all { it in setOf(0, 1, 2) } &&
            secretKeys.all { fieldTypes[it] == "secret" }
        if (!ok) throw LocalSettingsStoreError.TooLarge
    }

    fun withoutUnusedSecretText(): SettingsDraft {
        val cleaned = text.toMutableMap()
        for (key in secretKeys) {
            if (secrets[key] != 1) cleaned.remove(key)
        }
        return copy(text = cleaned)
    }

    fun toMap(): Map<String, Any?> = mapOf(
        "text" to text,
        "booleans" to booleans,
        "secrets" to secrets,
        "changed" to changed.sorted(),
        "initialText" to initialText,
        "initialBool" to initialBool,
        "secretKeys" to secretKeys.sorted(),
        "originalThresholds" to originalThresholds,
        "fieldTypes" to fieldTypes,
        "initialSecretConfigured" to initialSecretConfigured,
        "usesMMOL" to usesMMOL,
    )

    companion object {
        fun isThreshold(key: String): Boolean =
            key.startsWith("thresh_") || key == "alert_low" || key == "alert_high"

        fun from(
            settings: Map<String, Any?> = emptyMap(),
            fields: List<Map<String, Any?>> = emptyList(),
        ): SettingsDraft {
            val usesMMOL = settings["use_mmol"].asBoolOrNull() ?: false
            val text = LinkedHashMap<String, String>()
            val booleans = LinkedHashMap<String, Boolean>()
            val secretKeys = LinkedHashSet<String>()
            val originalThresholds = LinkedHashMap<String, Int>()
            val fieldTypes = LinkedHashMap<String, String>()
            val initialSecretConfigured = LinkedHashMap<String, Boolean>()

            for (field in fields) {
                val key = field["key"] as? String ?: continue
                val type = field["type"] as? String ?: "text"
                fieldTypes[key] = type
                if (type == "secret") {
                    secretKeys.add(key)
                    initialSecretConfigured[key] = settings["${key}_configured"].asBoolOrNull() ?: false
                }
                if (isThreshold(key)) {
                    settings[key].asIntOrNull()?.let { originalThresholds[key] = it }
                }
                if (type == "bool") {
                    booleans[key] = settings[key].asBoolOrNull() ?: false
                } else if (type != "secret") {
                    val thresholdInt = if (isThreshold(key)) settings[key].asIntOrNull() else null
                    if (usesMMOL && thresholdInt != null) {
                        text[key] = String.format(Locale.US, "%.2f", thresholdInt.toDouble() / 18.0)
                    } else {
                        text[key] = settings[key]?.toString() ?: ""
                    }
                }
            }
            return SettingsDraft(
                text = text,
                booleans = booleans,
                secrets = emptyMap(),
                changed = emptySet(),
                initialText = LinkedHashMap(text),
                initialBool = LinkedHashMap(booleans),
                secretKeys = secretKeys,
                originalThresholds = originalThresholds,
                fieldTypes = fieldTypes,
                initialSecretConfigured = initialSecretConfigured,
                usesMMOL = usesMMOL,
            )
        }

        fun fromMap(map: Map<String, Any?>): SettingsDraft? {
            fun stringMap(k: String): Map<String, String> =
                map[k].asStringMapOrNull()?.mapValues { it.value as? String ?: return emptyMap() } ?: emptyMap()
            fun boolMap(k: String): Map<String, Boolean> =
                map[k].asStringMapOrNull()?.mapValues { it.value.asBoolOrNull() ?: false } ?: emptyMap()
            fun intMap(k: String): Map<String, Int> =
                map[k].asStringMapOrNull()?.mapNotNull { (mk, mv) -> mv.asIntOrNull()?.let { mk to it } }?.toMap() ?: emptyMap()

            return SettingsDraft(
                text = stringMap("text"),
                booleans = boolMap("booleans"),
                secrets = intMap("secrets"),
                changed = (map["changed"].asStringListOrNull() ?: emptyList()).toSet(),
                initialText = stringMap("initialText"),
                initialBool = boolMap("initialBool"),
                secretKeys = (map["secretKeys"].asStringListOrNull() ?: emptyList()).toSet(),
                originalThresholds = intMap("originalThresholds"),
                fieldTypes = stringMap("fieldTypes"),
                initialSecretConfigured = boolMap("initialSecretConfigured"),
                usesMMOL = map["usesMMOL"].asBoolOrNull() ?: false,
            )
        }
    }
}

sealed interface SavePhase {
    data object Saving : SavePhase
    data object Checking : SavePhase
    data class Saved(val timestampMs: Long) : SavePhase
    data object Unconfirmed : SavePhase
    data class Failed(val detail: String) : SavePhase
}

data class SettingsFeedback(
    val title: String,
    val detail: String,
    val attention: Boolean,
) {
    companion object {
        const val SUCCESS_DURATION_MS = 5_000L

        private val ROUTINE_MESSAGES = setOf(
            "Updated on clock.",
            "Local changes discarded.",
            "Update cancelled. Your local changes are kept.",
            "These settings already match your clock.",
        )

        fun resolve(
            phase: SavePhase?,
            nowMs: Long,
            storage: String,
            update: String,
            message: String,
            updating: Boolean,
            loaded: Boolean,
            ready: Boolean,
            syncing: Boolean,
            includesConnection: Boolean,
        ): SettingsFeedback? {
            fun notice(title: String, detail: String, attention: Boolean = true) =
                SettingsFeedback(title, detail, attention)

            if (storage.isNotEmpty()) return notice("Local changes need attention", storage)
            if (updating) return null
            when (phase) {
                SavePhase.Unconfirmed -> return notice(
                    "Update not confirmed",
                    "Your changes are kept. Reconnect and check the clock’s saved settings before trying again.",
                )
                is SavePhase.Failed -> return notice("Couldn't update clock", phase.detail)
                SavePhase.Saving, SavePhase.Checking -> return notice(
                    "Confirming update…",
                    "Waiting for the clock to confirm its saved settings.",
                    attention = false,
                )
                else -> Unit
            }
            if (update.isNotEmpty() && update !in ROUTINE_MESSAGES) {
                return notice("Update needs attention", update)
            }
            if (message.isNotEmpty()) return notice("Clock needs attention", message)
            if (phase is SavePhase.Saved && nowMs - phase.timestampMs < SUCCESS_DURATION_MS) {
                return notice(
                    "Updated on clock",
                    "The clock confirmed that your settings were saved.",
                    attention = false,
                )
            }
            if (includesConnection) {
                if (!loaded) {
                    return notice(
                        "Updating settings…",
                        "Reading this clock’s settings for the first time.",
                        attention = false,
                    )
                }
                if (!ready && !syncing) {
                    return notice(
                        "Not connected",
                        "Your settings are available to edit. Move closer and retry the connection, or tap Update clock when your changes are ready.",
                    )
                }
            }
            return null
        }
    }
}

data class ClockTimeZone(
    val name: String,
    val posix: String,
    val observesDaylightSaving: Boolean,
) {
    companion object {
        val choices: List<ClockTimeZone> = CompanionSpec.timeZones.map {
            ClockTimeZone(it.name, it.posix, it.observesDaylightSaving)
        }

        private val transitionRegex = Regex("/0?2(?::00)?(?=,|$)")
        private val plusSignRegex = Regex("(?<![<0-9])\\+(?=[0-9])")

        fun matching(value: String): ClockTimeZone? {
            choices.firstOrNull { it.posix == value }?.let { return it }
            val normalized = value
                .replace(transitionRegex, "")
                .replace(plusSignRegex, "")
            return choices.firstOrNull { it.posix == normalized }
        }

        fun forPhoneTimeZone(timeZone: TimeZone = TimeZone.getDefault()): ClockTimeZone? {
            CompanionSpec.ianaToPosix[timeZone.id]?.let { posix ->
                choices.firstOrNull { it.posix == posix }?.let { return it }
            }
            val cal = Calendar.getInstance(TimeZone.getTimeZone("UTC"))
            val year = cal.get(Calendar.YEAR)
            cal.set(year, Calendar.JANUARY, 1, 0, 0, 0)
            val janMs = cal.timeInMillis
            cal.set(year, Calendar.JULY, 1, 0, 0, 0)
            val julMs = cal.timeInMillis
            val standardOffsetSec = minOf(timeZone.getOffset(janMs), timeZone.getOffset(julMs)) / 1000
            val hasDST = timeZone.useDaylightTime()
            if (!hasDST) {
                CompanionSpec.fixedOffsetToPosix[standardOffsetSec]?.let { posix ->
                    choices.firstOrNull { it.posix == posix }?.let { return it }
                }
                return fixedOffsetRule(standardOffsetSec, timeZone.id)
            }
            if (timeZone.id.startsWith("Europe/")) {
                return when (standardOffsetSec) {
                    0 -> choices.firstOrNull { it.posix == "GMT0BST,M3.5.0/1,M10.5.0" }
                    3600 -> choices.firstOrNull { it.posix == "CET-1CEST,M3.5.0,M10.5.0/3" }
                    7200 -> choices.firstOrNull { it.posix == "EET-2EEST,M3.5.0/3,M10.5.0/4" }
                    else -> null
                }
            }
            return null
        }

        private fun fixedOffsetRule(secondsFromGMT: Int, identifier: String): ClockTimeZone? {
            if (secondsFromGMT % 60 != 0) return null
            val totalMinutes = secondsFromGMT / 60
            val absMinutes = abs(totalMinutes)
            val hours = absMinutes / 60
            val minutes = absMinutes % 60
            if (hours > 14) return null
            val isoSign = if (totalMinutes >= 0) "+" else "-"
            val posixSign = if (totalMinutes > 0) "-" else ""
            val label = if (minutes == 0) {
                String.format(Locale.US, "<%s%02d>", isoSign, hours)
            } else {
                String.format(Locale.US, "<%s%02d%02d>", isoSign, hours, minutes)
            }
            val offset = if (minutes == 0) {
                "$posixSign$hours"
            } else {
                String.format(Locale.US, "%s%d:%02d", posixSign, hours, minutes)
            }
            val posix = label + offset
            if (posix.toByteArray(Charsets.UTF_8).size > 63) return null
            val city = identifier.split('/').lastOrNull()?.replace('_', ' ') ?: "Local"
            val displayOffset = if (minutes == 0) {
                String.format(Locale.US, "UTC%s%d", isoSign, hours)
            } else {
                String.format(Locale.US, "UTC%s%d:%02d", isoSign, hours, minutes)
            }
            return ClockTimeZone("$displayOffset · $city", posix, false)
        }
    }
}

data class NearbyNetwork(
    val ssid: String,
    val rssi: Int,
    val enterprise: Boolean,
    val open: Boolean,
) {
    val signal: String
        get() = when {
            rssi >= -60 -> "Strong signal"
            rssi >= -75 -> "Good signal"
            else -> "Weak signal"
        }

    companion object {
        fun sorted(results: List<Map<String, Any?>>): List<NearbyNetwork> {
            val unique = LinkedHashMap<String, NearbyNetwork>()
            for (result in results) {
                val ssid = (result["ssid"] as? String)?.takeIf { it.isNotEmpty() } ?: continue
                val network = NearbyNetwork(
                    ssid = ssid,
                    rssi = result["rssi"].asIntOrNull() ?: -100,
                    enterprise = result["enterprise"].asBoolOrNull() ?: false,
                    open = result["auth"].asIntOrNull() == 0,
                )
                val existing = unique[ssid]
                if (existing == null || network.rssi > existing.rssi) {
                    unique[ssid] = network
                }
            }
            return unique.values.sortedWith(
                compareByDescending<NearbyNetwork> { it.rssi }.thenBy { it.ssid }
            )
        }
    }
}

object ClockUpdateTime {
    val choices: Map<Int, String> = (0 until 24).associateWith { hour ->
        val h12 = if (hour % 12 == 0) 12 else hour % 12
        "$h12:00 ${if (hour < 12) "AM" else "PM"}"
    }
}

object FriendlyLabels {
    fun label(key: String): String =
        CompanionSpec.fieldLabels[key] ?: key.replace('_', ' ').replaceFirstChar { it.uppercase(Locale.US) }

    fun choicesFor(key: String): Map<Int, String>? = when (key) {
        "auto_update_hour" -> ClockUpdateTime.choices
        else -> CompanionSpec.fieldChoices[key]
    }

    fun preferredFields(fields: List<Map<String, Any?>>): List<Map<String, Any?>> {
        if (fields.none { it["key"] == "ambient_character" }) return fields
        return fields.filter { it["key"] != "ambient_creature" }
    }

    fun trendArrow(trend: String?): String = when (trend) {
        "RisingFast" -> "↑↑"
        "Rising" -> "↑"
        "FortyFiveUp" -> "↗"
        "Flat" -> "→"
        "FortyFiveDown" -> "↘"
        "Falling" -> "↓"
        "FallingFast" -> "↓↓"
        else -> ""
    }

    fun formatBrightnessPct(raw: Int): String {
        val pct = (raw.toDouble() / 255.0 * 100.0).roundToInt().coerceIn(5, 100)
        return "$pct%"
    }
}
