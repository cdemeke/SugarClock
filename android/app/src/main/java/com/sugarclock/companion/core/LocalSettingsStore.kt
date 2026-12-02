package com.sugarclock.companion.core

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

sealed class LocalSettingsStoreError(override val message: String) : Exception(message) {
    data object InvalidData :
        LocalSettingsStoreError("The local settings draft could not be read. Connect to the clock to load its current settings.")

    data object UnsupportedVersion :
        LocalSettingsStoreError("This local settings draft requires a newer version of SugarClock.")

    data object TooLarge :
        LocalSettingsStoreError("These settings are too large to keep locally. Shorten the pending entries.")

    data class Unavailable(val reason: String = "") :
        LocalSettingsStoreError("The secure local settings store is unavailable. Unlock your phone and try again.")
}

data class LocalSettingsSnapshot(
    val settingsJson: String,
    val fieldsJson: String,
    val draft: SettingsDraft,
    val lastSyncedMs: Long,
    val submittedDraft: SettingsDraft? = null,
) {
    fun settings(): Map<String, Any?> {
        if (settingsJson.toByteArray(Charsets.UTF_8).size > LocalSettingsCodec.MAXIMUM_JSON_BYTES) {
            throw LocalSettingsStoreError.InvalidData
        }
        val decoded = JsonCodec.decodeObjectOrNull(settingsJson) ?: throw LocalSettingsStoreError.InvalidData
        return redactedSettings(decoded, fields())
    }

    fun fields(): List<Map<String, Any?>> {
        if (fieldsJson.toByteArray(Charsets.UTF_8).size > LocalSettingsCodec.MAXIMUM_JSON_BYTES) {
            throw LocalSettingsStoreError.InvalidData
        }
        val decoded = JsonCodec.decodeArrayOfObjectsOrNull(fieldsJson)
            ?: throw LocalSettingsStoreError.InvalidData
        return safeFields(decoded)
    }

    internal fun normalized(): LocalSettingsSnapshot {
        val schema = fields()
        draft.validateForStorage()
        submittedDraft?.validateForStorage()
        return create(
            settings = settings(),
            fields = schema,
            draft = draft,
            lastSyncedMs = lastSyncedMs,
            submittedDraft = submittedDraft,
        )
    }

    companion object {
        private val WIFI_METADATA_KEYS = setOf(
            "wifi_ssid", "wifi_security", "wifi_eap_method",
            "wifi_identity", "wifi_anon_identity", "wifi_validate_ca",
        )

        fun create(
            settings: Map<String, Any?>,
            fields: List<Map<String, Any?>>,
            draft: SettingsDraft? = null,
            lastSyncedMs: Long = System.currentTimeMillis(),
            submittedDraft: SettingsDraft? = null,
        ): LocalSettingsSnapshot {
            val safeFields = safeFields(fields)
            val safeSettings = redactedSettings(settings, safeFields)
            val settingsJson = JsonCodec.encodeSorted(safeSettings)
            val fieldsJson = JsonCodec.encodeSortedList(safeFields)
            val resolvedDraft = (draft ?: SettingsDraft.from(safeSettings, safeFields)).withoutUnusedSecretText()
            return LocalSettingsSnapshot(
                settingsJson = settingsJson,
                fieldsJson = fieldsJson,
                draft = resolvedDraft,
                lastSyncedMs = lastSyncedMs,
                submittedDraft = submittedDraft?.withoutUnusedSecretText(),
            )
        }

        private fun safeFields(fields: List<Map<String, Any?>>): List<Map<String, Any?>> {
            if (fields.size > 192) throw LocalSettingsStoreError.TooLarge
            val seen = HashSet<String>()
            return fields.map { field ->
                val key = (field["key"] as? String)?.takeIf {
                    it.isNotEmpty() && it.toByteArray(Charsets.UTF_8).size <= 96
                } ?: throw LocalSettingsStoreError.InvalidData
                val type = (field["type"] as? String)?.takeIf {
                    it.toByteArray(Charsets.UTF_8).size <= 32
                } ?: throw LocalSettingsStoreError.InvalidData
                if (!seen.add(key)) throw LocalSettingsStoreError.InvalidData
                val safe = LinkedHashMap<String, Any?>()
                safe["key"] = key
                safe["type"] = type
                for (name in listOf("min", "max", "max_length")) {
                    val v = field[name]
                    if (v is Number) safe[name] = v
                }
                safe
            }
        }

        private fun redactedSettings(
            settings: Map<String, Any?>,
            fields: List<Map<String, Any?>>,
        ): Map<String, Any?> {
            val secrets = CompanionSpec.knownSecrets +
                fields.filter { it["type"] == "secret" }.mapNotNull { it["key"] as? String }
            val allowed = (fields.mapNotNull { it["key"] as? String }.toSet() + WIFI_METADATA_KEYS) - secrets
            val safe = LinkedHashMap<String, Any?>()
            for (key in allowed) {
                val value = settings[key]
                if (value is String || value is Boolean || value is Number) {
                    safe[key] = value
                }
            }
            for (key in secrets) {
                settings["${key}_configured"].asBoolOrNull()?.let { safe["${key}_configured"] = it }
            }
            return safe
        }
    }
}

interface LocalSettingsStore {
    fun load(clockId: String): LocalSettingsSnapshot?
    fun save(snapshot: LocalSettingsSnapshot, clockId: String)
    fun remove(clockId: String)
}

object LocalSettingsCodec {
    const val MAXIMUM_BYTES = 128 * 1024
    const val MAXIMUM_JSON_BYTES = 32 * 1024

    fun validateId(id: String) {
        val valid = id.isNotEmpty() &&
            id.toByteArray(Charsets.UTF_8).size <= 128 &&
            id.all { it.isLetterOrDigit() || it in setOf('-', '_', '.', ':') }
        if (!valid) throw LocalSettingsStoreError.InvalidData
    }

    fun encode(snapshot: LocalSettingsSnapshot): ByteArray {
        val safe = snapshot.normalized()
        if (safe.settingsJson.toByteArray(Charsets.UTF_8).size > MAXIMUM_JSON_BYTES ||
            safe.fieldsJson.toByteArray(Charsets.UTF_8).size > MAXIMUM_JSON_BYTES
        ) {
            throw LocalSettingsStoreError.TooLarge
        }
        val envelope = mapOf(
            "version" to 1,
            "snapshot" to mapOf(
                "settingsJSON" to safe.settingsJson,
                "fieldsJSON" to safe.fieldsJson,
                "draft" to safe.draft.toMap(),
                "lastSyncedMs" to safe.lastSyncedMs,
                "submittedDraft" to safe.submittedDraft?.toMap(),
            ),
        )
        val bytes = JsonCodec.encodeSorted(envelope).toByteArray(Charsets.UTF_8)
        if (bytes.size > MAXIMUM_BYTES) throw LocalSettingsStoreError.TooLarge
        return bytes
    }

    fun decode(data: ByteArray): LocalSettingsSnapshot {
        if (data.size > MAXIMUM_BYTES) throw LocalSettingsStoreError.TooLarge
        val obj = JsonCodec.decodeObjectOrNull(data.toString(Charsets.UTF_8))
            ?: throw LocalSettingsStoreError.InvalidData
        val version = obj["version"].asIntOrNull() ?: throw LocalSettingsStoreError.InvalidData
        if (version != 1) throw LocalSettingsStoreError.UnsupportedVersion
        val snap = obj["snapshot"].asStringMapOrNull() ?: throw LocalSettingsStoreError.InvalidData
        val settingsJson = snap["settingsJSON"] as? String ?: throw LocalSettingsStoreError.InvalidData
        val fieldsJson = snap["fieldsJSON"] as? String ?: throw LocalSettingsStoreError.InvalidData
        val draftMap = snap["draft"].asStringMapOrNull() ?: throw LocalSettingsStoreError.InvalidData
        val draft = SettingsDraft.fromMap(draftMap) ?: throw LocalSettingsStoreError.InvalidData
        val lastSyncedMs = snap["lastSyncedMs"].asLongOrNull() ?: throw LocalSettingsStoreError.InvalidData
        val submittedDraft = snap["submittedDraft"]?.asStringMapOrNull()?.let { SettingsDraft.fromMap(it) }
        return LocalSettingsSnapshot(
            settingsJson = settingsJson,
            fieldsJson = fieldsJson,
            draft = draft,
            lastSyncedMs = lastSyncedMs,
            submittedDraft = submittedDraft,
        ).normalized()
    }
}

/**
 * Hardware-backed AndroidKeyStore AES-256-GCM encrypted workspace storage.
 * Device-only (excluded from cloud backup), never falls back to plaintext SharedPreferences.
 */
class AndroidKeystoreLocalSettingsStore(context: Context) : LocalSettingsStore {
    private val dir = File(context.noBackupFilesDir, "local-settings-v1").apply { mkdirs() }

    private fun fileFor(clockId: String): File {
        val safeName = clockId.replace(Regex("[^A-Za-z0-9._-]"), "_")
        return File(dir, "$safeName.enc")
    }

    private fun secretKey(): SecretKey {
        val ks = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (ks.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val keyGen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        val spec = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        keyGen.init(spec)
        return keyGen.generateKey()
    }

    override fun load(clockId: String): LocalSettingsSnapshot? {
        LocalSettingsCodec.validateId(clockId)
        val file = fileFor(clockId)
        if (!file.exists()) return null
        val blob = try {
            file.readBytes()
        } catch (e: Exception) {
            throw LocalSettingsStoreError.Unavailable(e.message ?: "read")
        }
        if (blob.size < 13) throw LocalSettingsStoreError.InvalidData
        val iv = blob.copyOfRange(0, 12)
        val ciphertext = blob.copyOfRange(12, blob.size)
        val plaintext = try {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, secretKey(), GCMParameterSpec(128, iv))
            cipher.doFinal(ciphertext)
        } catch (e: Exception) {
            throw LocalSettingsStoreError.Unavailable(e.message ?: "decrypt")
        }
        return LocalSettingsCodec.decode(plaintext)
    }

    override fun save(snapshot: LocalSettingsSnapshot, clockId: String) {
        LocalSettingsCodec.validateId(clockId)
        val data = LocalSettingsCodec.encode(snapshot)
        val blob = try {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.ENCRYPT_MODE, secretKey())
            val iv = cipher.iv
            val encrypted = cipher.doFinal(data)
            iv + encrypted
        } catch (e: Exception) {
            throw LocalSettingsStoreError.Unavailable(e.message ?: "encrypt")
        }
        try {
            val target = fileFor(clockId)
            val tmp = File(dir, "${target.name}.tmp")
            tmp.writeBytes(blob)
            if (!tmp.renameTo(target)) {
                target.writeBytes(blob)
                tmp.delete()
            }
        } catch (e: Exception) {
            throw LocalSettingsStoreError.Unavailable(e.message ?: "write")
        }
    }

    override fun remove(clockId: String) {
        LocalSettingsCodec.validateId(clockId)
        val file = fileFor(clockId)
        if (file.exists() && !file.delete()) {
            throw LocalSettingsStoreError.Unavailable("delete")
        }
    }

    companion object {
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val KEY_ALIAS = "com.sugarclock.companion.local_settings.v1"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
    }
}

class MemoryLocalSettingsStore : LocalSettingsStore {
    private val records = LinkedHashMap<String, ByteArray>()

    override fun load(clockId: String): LocalSettingsSnapshot? {
        LocalSettingsCodec.validateId(clockId)
        return records[clockId]?.let(LocalSettingsCodec::decode)
    }

    override fun save(snapshot: LocalSettingsSnapshot, clockId: String) {
        LocalSettingsCodec.validateId(clockId)
        records[clockId] = LocalSettingsCodec.encode(snapshot)
    }

    override fun remove(clockId: String) {
        LocalSettingsCodec.validateId(clockId)
        records.remove(clockId)
    }
}
