package com.sugarclock.companion.core

import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener

/**
 * Deterministic JSON helpers shared by wire protocol, local HTTP client,
 * schema cache, and encrypted local workspace storage.
 */
object JsonCodec {
    fun encodeSorted(map: Map<String, Any?>): String = toCanonicalString(map)

    fun encodeSortedList(list: List<Any?>): String = toCanonicalString(list)

    fun decodeObject(text: String): Map<String, Any?> {
        val obj = JSONObject(text)
        return jsonObjectToMap(obj)
    }

    fun decodeArray(text: String): List<Any?> {
        val arr = JSONArray(text)
        return jsonArrayToList(arr)
    }

    fun decodeObjectOrNull(text: String): Map<String, Any?>? = runCatching {
        if (text.trimStart().startsWith("{")) decodeObject(text) else null
    }.getOrNull()

    // JSONObject(String) accepts trailing input. A verified snapshot must
    // contain exactly one response, with no lossy UTF-8 replacement.
    fun decodeSingleObjectOrNull(bytes: ByteArray): Map<String, Any?>? = runCatching {
        val text = bytes.decodeToString(throwOnInvalidSequence = true)
        require('\u0000' !in text)
        val tokens = JSONTokener(text)
        val obj = JSONObject(tokens)
        require(tokens.nextClean() == '\u0000')
        jsonObjectToMap(obj)
    }.getOrNull()

    fun decodeArrayOfObjectsOrNull(text: String): List<Map<String, Any?>>? = runCatching {
        val list = decodeArray(text)
        if (list.all { it is Map<*, *> }) {
            @Suppress("UNCHECKED_CAST")
            list as List<Map<String, Any?>>
        } else null
    }.getOrNull()

    private fun jsonObjectToMap(obj: JSONObject): Map<String, Any?> {
        val out = LinkedHashMap<String, Any?>()
        val keys = obj.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            out[key] = normalizeFromJson(obj.get(key))
        }
        return out
    }

    private fun jsonArrayToList(arr: JSONArray): List<Any?> {
        val out = ArrayList<Any?>(arr.length())
        for (i in 0 until arr.length()) {
            out.add(normalizeFromJson(arr.get(i)))
        }
        return out
    }

    private fun normalizeFromJson(value: Any?): Any? = when (value) {
        null, JSONObject.NULL -> null
        is JSONObject -> jsonObjectToMap(value)
        is JSONArray -> jsonArrayToList(value)
        is Boolean -> value
        is Int -> value
        is Long -> if (value in Int.MIN_VALUE..Int.MAX_VALUE) value.toInt() else value
        is Number -> value.toDouble()
        is String -> value
        else -> value.toString()
    }

    private fun toCanonicalString(value: Any?): String = when (value) {
        null, JSONObject.NULL -> "null"
        is Boolean -> if (value) "true" else "false"
        is Int, is Long, is Short, is Byte -> value.toString()
        is Double -> {
            require(value.isFinite()) { "Non-finite number" }
            if (value == value.toLong().toDouble()) value.toLong().toString() else value.toString()
        }
        is Float -> {
            require(value.isFinite()) { "Non-finite number" }
            value.toString()
        }
        is Number -> value.toString()
        is String -> JSONObject.quote(value)
        is Map<*, *> -> {
            val entries = value.entries
                .map { (k, v) -> k.toString() to v }
                .sortedBy { it.first }
            buildString {
                append('{')
                entries.forEachIndexed { idx, (k, v) ->
                    if (idx > 0) append(',')
                    append(JSONObject.quote(k))
                    append(':')
                    append(toCanonicalString(v))
                }
                append('}')
            }
        }
        is Iterable<*> -> {
            buildString {
                append('[')
                var first = true
                for (item in value) {
                    if (!first) append(',')
                    first = false
                    append(toCanonicalString(item))
                }
                append(']')
            }
        }
        else -> JSONObject.quote(value.toString())
    }
}

fun Any?.asIntOrNull(): Int? = when (this) {
    is Boolean -> null
    is Int -> this
    is Long -> if (this in Int.MIN_VALUE..Int.MAX_VALUE) this.toInt() else null
    is Number -> {
        val d = this.toDouble()
        if (d.isFinite() && d == d.toInt().toDouble()) d.toInt() else null
    }
    else -> null
}

fun Any?.asLongOrNull(): Long? = when (this) {
    is Boolean -> null
    is Int -> this.toLong()
    is Long -> this
    is Number -> {
        val d = this.toDouble()
        if (d.isFinite() && d == d.toLong().toDouble()) d.toLong() else null
    }
    else -> null
}

fun Any?.asDoubleOrNull(): Double? = when (this) {
    is Boolean -> null
    is Number -> this.toDouble().takeIf { it.isFinite() }
    else -> null
}

fun Any?.asBoolOrNull(): Boolean? = this as? Boolean

@Suppress("UNCHECKED_CAST")
fun Any?.asStringMapOrNull(): Map<String, Any?>? = this as? Map<String, Any?>

@Suppress("UNCHECKED_CAST")
fun Any?.asMapListOrNull(): List<Map<String, Any?>>? {
    val list = this as? List<*> ?: return null
    return if (list.all { it is Map<*, *> }) list as List<Map<String, Any?>> else null
}

fun Any?.asStringListOrNull(): List<String>? {
    val list = this as? List<*> ?: return null
    return if (list.all { it is String }) list.map { it as String } else null
}

fun jsonValuesEqual(a: Any?, b: Any?): Boolean {
    if (a === b) return true
    if (a == null || b == null) return false
    if (a is Boolean || b is Boolean) return a is Boolean && b is Boolean && a == b
    if (a is Number && b is Number) return a.toDouble() == b.toDouble()
    return a == b
}
