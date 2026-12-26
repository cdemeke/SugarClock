#!/usr/bin/env python3
"""Deterministic code generator for shared SugarClock companion specifications.

Reads the canonical JSON specifications in `protocol/companion/` and emits:
  - include/ble_schema_fingerprint.h
  - ios/SugarClock/Core/GeneratedCompanionSpec.swift
  - android/app/src/main/java/com/sugarclock/companion/core/GeneratedCompanionSpec.kt

Run with `--check` in CI or tests to verify that generated C++, Kotlin and Swift files
are 100% synchronized with `protocol/companion/*.json`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC_DIR = ROOT / "protocol" / "companion"
SWIFT_OUT = ROOT / "ios" / "SugarClock" / "Core" / "GeneratedCompanionSpec.swift"
KOTLIN_OUT = (
    ROOT
    / "android"
    / "app"
    / "src"
    / "main"
    / "java"
    / "com"
    / "sugarclock"
    / "companion"
    / "core"
    / "GeneratedCompanionSpec.kt"
)


def load_json(name: str) -> dict:
    return json.loads((SPEC_DIR / name).read_text(encoding="utf-8"))


def ble_fingerprint(schema: dict) -> str:
    # Preserve field order. Only BLE descriptors (never settings or labels) participate.
    data = json.dumps(schema["fields"], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()[:24]


def esc(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("$", "\\$")
    )


def esc_swift(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def hex_int(raw: str) -> int:
    return int(raw, 16)


def generate_swift(
    schema: dict,
    timezones: dict,
    tokens: dict,
    glyphs: dict,
    companions: dict,
    help_topics: dict,
) -> str:
    proto = schema["protocol"]
    lines: list[str] = [
        "// GENERATED FILE — DO NOT EDIT DIRECTLY.",
        "// Source: protocol/companion/*.json via scripts/generate_companion_spec.py",
        "import Foundation",
        "",
        "public enum CompanionSpec {",
        "    public struct FieldSpec: Sendable, Equatable {",
        "        public let key: String",
        "        public let type: String",
        "        public let min: Int?",
        "        public let max: Int?",
        "        public let maxLength: Int?",
        "        public init(key: String, type: String, min: Int? = nil, max: Int? = nil, maxLength: Int? = nil) {",
        "            self.key = key; self.type = type; self.min = min; self.max = max; self.maxLength = maxLength",
        "        }",
        "    }",
        "",
        "    public struct TimeZoneSpec: Sendable, Equatable {",
        "        public let name: String",
        "        public let posix: String",
        "        public let observesDaylightSaving: Bool",
        "    }",
        "",
        "    public struct PetSpec: Sendable, Equatable {",
        "        public let id: Int",
        "        public let name: String",
        "        public let species: String",
        "        public let description: String",
        "        public let sprite: [String]",
        "    }",
        "",
        "    public struct HelpTopicSpec: Sendable, Equatable {",
        "        public let id: String",
        "        public let icon: String",
        "        public let title: String",
        "        public let subtitle: String",
        "        public let steps: [String]",
        "        public let showHardwareButtons: Bool",
        "    }",
        "",
        "    public enum ProtocolConstants {",
        f'        public static let serviceUUID = "{esc_swift(proto["service_uuid"])}"',
        f'        public static let requestUUID = "{esc_swift(proto["request_uuid"])}"',
        f'        public static let responseUUID = "{esc_swift(proto["response_uuid"])}"',
        f'        public static let localOnlyUUIDPrefix = "{esc_swift(proto["local_only_uuid_prefix"])}"',
        f'        public static let maxMessageBytes = {proto["max_message_bytes"]}',
        f'        public static let maxPacketBytes = {proto["max_packet_bytes"]}',
        f'        public static let connectionTimeoutMs = {proto["connection_timeout_ms"]}',
        f'        public static let discoveryTimeoutMs = {proto["discovery_timeout_ms"]}',
        f'        public static let newClockMaxAttempts = {proto["new_clock_max_attempts"]}',
        "        public static let localCapabilities: [String] = ["
        + ", ".join(f'"{esc_swift(c)}"' for c in proto["local_capabilities"])
        + "]",
        "    }",
        "",
        "    public static let colorKeys: [String] = ["
        + ", ".join(f'"{esc_swift(k)}"' for k in schema["color_keys"])
        + "]",
        "    public static let knownSecrets: Set<String> = ["
        + ", ".join(f'"{esc_swift(k)}"' for k in schema["known_secrets"])
        + "]",
        "",
        f'    public static let bleFingerprint = "{ble_fingerprint(schema)}"',
        "    public static let bleFields: [FieldSpec] = [",
    ]
    for f in schema["fields"]:
        args = [f'key: "{esc_swift(f["key"])}"', f'type: "{esc_swift(f["type"])}"']
        if "min" in f:
            args.append(f'min: {f["min"]}')
        if "max" in f:
            args.append(f'max: {f["max"]}')
        if "max_length" in f:
            args.append(f'maxLength: {f["max_length"]}')
        lines.append(f"        FieldSpec({', '.join(args)}),")
    lines.append("    ]")
    lines.append("")
    lines.append("    // Patient selection requires the web picker. Keep it out of local editing and previews.")
    lines.append('    public static let fields = bleFields.filter { $0.key != "libre_patient_id" }')
    lines.append("    public static let wifiMetadata: [FieldSpec] = [")
    for f in schema["wifi_metadata"]:
        args = [f'key: "{esc_swift(f["key"])}"', f'type: "{esc_swift(f["type"])}"']
        if "min" in f:
            args.append(f'min: {f["min"]}')
        if "max" in f:
            args.append(f'max: {f["max"]}')
        if "max_length" in f:
            args.append(f'maxLength: {f["max_length"]}')
        lines.append(f"        FieldSpec({', '.join(args)}),")
    lines.append("    ]")
    lines.append("")
    lines.append("    public static let fieldLabels: [String: String] = [")
    for k, v in schema["field_labels"].items():
        lines.append(f'        "{esc_swift(k)}": "{esc_swift(v)}",')
    lines.append("    ]")
    lines.append("")
    lines.append("    public static let fieldChoices: [String: [Int: String]] = [")
    for k, mapping in schema["field_choices"].items():
        inner = ", ".join(f'{int(ik)}: "{esc_swift(iv)}"' for ik, iv in mapping.items())
        lines.append(f'        "{esc_swift(k)}": [{inner}],')
    lines.append("    ]")
    lines.append("")
    lines.append("    public static let friendlyDisplayModes: [String: String] = [")
    for k, v in schema["friendly_display_modes"].items():
        lines.append(f'        "{esc_swift(k)}": "{esc_swift(v)}",')
    lines.append("    ]")
    lines.append("")
    lines.append("    public static let timeZones: [TimeZoneSpec] = [")
    for tz in timezones["choices"]:
        dst = "true" if tz["dst"] else "false"
        lines.append(
            f'        TimeZoneSpec(name: "{esc_swift(tz["name"])}", posix: "{esc_swift(tz["posix"])}", observesDaylightSaving: {dst}),'
        )
    lines.append("    ]")
    lines.append("")
    lines.append("    public static let ianaToPosix: [String: String] = [")
    for k, v in timezones["iana_to_posix"].items():
        lines.append(f'        "{esc_swift(k)}": "{esc_swift(v)}",')
    lines.append("    ]")
    lines.append("")
    lines.append("    public static let fixedOffsetToPosix: [Int: String] = [")
    for k, v in timezones["fixed_by_offset"].items():
        lines.append(f'        {int(k)}: "{esc_swift(v)}",')
    lines.append("    ]")
    lines.append("")
    lines.append("    public static let petPalette: [Character: UInt32] = [")
    for k, v in companions["palette"].items():
        lines.append(f'        "{esc_swift(k)}": 0x{hex_int(v):06X},')
    lines.append("    ]")
    lines.append("")
    lines.append("    public static let pets: [PetSpec] = [")
    for pet in companions["pets"]:
        sprite = ", ".join(f'"{esc_swift(r)}"' for r in pet["sprite"])
        lines.append(
            f'        PetSpec(id: {pet["id"]}, name: "{esc_swift(pet["name"])}", species: "{esc_swift(pet["species"])}", description: "{esc_swift(pet["description"])}", sprite: [{sprite}]),'
        )
    lines.append("    ]")
    lines.append("")
    lines.append("    public static let ledGlyphs: [Character: [String]] = [")
    for ch, rows in glyphs["glyphs"].items():
        row_list = ", ".join(f'"{esc_swift(r)}"' for r in rows)
        lines.append(f'        "{esc_swift(ch)}": [{row_list}],')
    lines.append("    ]")
    lines.append("")
    lines.append(
        "    public static let sunSprite: [String] = ["
        + ", ".join(f'"{esc_swift(r)}"' for r in glyphs["sun_sprite"])
        + "]"
    )
    lines.append("")
    lines.append("    public enum DesignTokens {")
    for name, pair in tokens["adaptive"].items():
        camel = "".join(
            part.capitalize() if i > 0 else part
            for i, part in enumerate(name.split("_"))
        )
        lines.append(
            f"        public static let {camel}: (light: UInt32, dark: UInt32) = (0x{hex_int(pair['light']):06X}, 0x{hex_int(pair['dark']):06X})"
        )
    for name, raw in tokens["fixed"].items():
        camel = "".join(
            part.capitalize() if i > 0 else part
            for i, part in enumerate(name.split("_"))
        )
        lines.append(f"        public static let {camel}: UInt32 = 0x{hex_int(raw):06X}")
    lines.append("    }")
    lines.append("")
    lines.append("    public static func helpTopics(phoneName: String = \"iPhone\") -> [HelpTopicSpec] {")
    lines.append("        [")
    for topic in help_topics["topics"]:
        steps = ", ".join(
            f'"{esc_swift(s)}".replacingOccurrences(of: "{{phone}}", with: phoneName)'
            for s in topic["steps"]
        )
        hw = "true" if topic["show_hardware_buttons"] else "false"
        lines.append(
            f'            HelpTopicSpec(id: "{esc_swift(topic["id"])}", icon: "{esc_swift(topic["icon"])}", title: "{esc_swift(topic["title"])}", subtitle: "{esc_swift(topic["subtitle"])}", steps: [{steps}], showHardwareButtons: {hw}),'
        )
    lines.append("        ]")
    lines.append("    }")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def generate_kotlin(
    schema: dict,
    timezones: dict,
    tokens: dict,
    glyphs: dict,
    companions: dict,
    help_topics: dict,
) -> str:
    proto = schema["protocol"]
    lines: list[str] = [
        "// GENERATED FILE — DO NOT EDIT DIRECTLY.",
        "// Source: protocol/companion/*.json via scripts/generate_companion_spec.py",
        "package com.sugarclock.companion.core",
        "",
        "object CompanionSpec {",
        "    data class FieldSpec(",
        "        val key: String,",
        "        val type: String,",
        "        val min: Int? = null,",
        "        val max: Int? = null,",
        "        val maxLength: Int? = null,",
        "    )",
        "",
        "    data class TimeZoneSpec(",
        "        val name: String,",
        "        val posix: String,",
        "        val observesDaylightSaving: Boolean,",
        "    )",
        "",
        "    data class PetSpec(",
        "        val id: Int,",
        "        val key: String,",
        "        val name: String,",
        "        val species: String,",
        "        val description: String,",
        "        val sprite: List<String>,",
        "    )",
        "",
        "    data class HelpTopicSpec(",
        "        val id: String,",
        "        val icon: String,",
        "        val title: String,",
        "        val subtitle: String,",
        "        val steps: List<String>,",
        "        val showHardwareButtons: Boolean,",
        "    )",
        "",
        "    data class AdaptiveColor(val light: Long, val dark: Long)",
        "",
        "    object ProtocolConstants {",
        f'        const val SERVICE_UUID = "{esc(proto["service_uuid"])}"',
        f'        const val REQUEST_UUID = "{esc(proto["request_uuid"])}"',
        f'        const val RESPONSE_UUID = "{esc(proto["response_uuid"])}"',
        f'        const val LOCAL_ONLY_UUID_PREFIX = "{esc(proto["local_only_uuid_prefix"])}"',
        f'        const val MAX_MESSAGE_BYTES = {proto["max_message_bytes"]}',
        f'        const val MAX_PACKET_BYTES = {proto["max_packet_bytes"]}',
        f'        const val CONNECTION_TIMEOUT_MS = {proto["connection_timeout_ms"]}L',
        f'        const val DISCOVERY_TIMEOUT_MS = {proto["discovery_timeout_ms"]}L',
        f'        const val NEW_CLOCK_MAX_ATTEMPTS = {proto["new_clock_max_attempts"]}',
        "        val localCapabilities: List<String> = listOf("
        + ", ".join(f'"{esc(c)}"' for c in proto["local_capabilities"])
        + ")",
        "    }",
        "",
        "    val colorKeys: Set<String> = setOf("
        + ", ".join(f'"{esc(k)}"' for k in schema["color_keys"])
        + ")",
        "    val knownSecrets: Set<String> = setOf("
        + ", ".join(f'"{esc(k)}"' for k in schema["known_secrets"])
        + ")",
        "",
        f'    const val BLE_FINGERPRINT = "{ble_fingerprint(schema)}"',
        "    val bleFields: List<FieldSpec> = listOf(",
    ]
    for f in schema["fields"]:
        args = [f'key = "{esc(f["key"])}"', f'type = "{esc(f["type"])}"']
        if "min" in f:
            args.append(f'min = {f["min"]}')
        if "max" in f:
            args.append(f'max = {f["max"]}')
        if "max_length" in f:
            args.append(f'maxLength = {f["max_length"]}')
        lines.append(f"        FieldSpec({', '.join(args)}),")
    lines.append("    )")
    lines.append("")
    lines.append("    // Patient selection requires the web picker. Keep it out of local editing and previews.")
    lines.append('    val fields = bleFields.filterNot { it.key == "libre_patient_id" }')
    lines.append("    val wifiMetadata: List<FieldSpec> = listOf(")
    for f in schema["wifi_metadata"]:
        args = [f'key = "{esc(f["key"])}"', f'type = "{esc(f["type"])}"']
        if "min" in f:
            args.append(f'min = {f["min"]}')
        if "max" in f:
            args.append(f'max = {f["max"]}')
        if "max_length" in f:
            args.append(f'maxLength = {f["max_length"]}')
        lines.append(f"        FieldSpec({', '.join(args)}),")
    lines.append("    )")
    lines.append("")
    lines.append("    val fieldLabels: Map<String, String> = mapOf(")
    for k, v in schema["field_labels"].items():
        lines.append(f'        "{esc(k)}" to "{esc(v)}",')
    lines.append("    )")
    lines.append("")
    lines.append("    val fieldChoices: Map<String, Map<Int, String>> = mapOf(")
    for k, mapping in schema["field_choices"].items():
        inner = ", ".join(f'{int(ik)} to "{esc(iv)}"' for ik, iv in mapping.items())
        lines.append(f'        "{esc(k)}" to mapOf({inner}),')
    lines.append("    )")
    lines.append("")
    lines.append("    val friendlyDisplayModes: Map<String, String> = mapOf(")
    for k, v in schema["friendly_display_modes"].items():
        lines.append(f'        "{esc(k)}" to "{esc(v)}",')
    lines.append("    )")
    lines.append("")
    lines.append("    val timeZones: List<TimeZoneSpec> = listOf(")
    for tz in timezones["choices"]:
        dst = "true" if tz["dst"] else "false"
        lines.append(
            f'        TimeZoneSpec("{esc(tz["name"])}", "{esc(tz["posix"])}", {dst}),'
        )
    lines.append("    )")
    lines.append("")
    lines.append("    val ianaToPosix: Map<String, String> = mapOf(")
    for k, v in timezones["iana_to_posix"].items():
        lines.append(f'        "{esc(k)}" to "{esc(v)}",')
    lines.append("    )")
    lines.append("")
    lines.append("    val fixedOffsetToPosix: Map<Int, String> = mapOf(")
    for k, v in timezones["fixed_by_offset"].items():
        lines.append(f'        {int(k)} to "{esc(v)}",')
    lines.append("    )")
    lines.append("")
    lines.append("    val petPalette: Map<Char, Int> = mapOf(")
    for k, v in companions["palette"].items():
        lines.append(f"        '{esc(k)}' to 0x{hex_int(v):06X},")
    lines.append("    )")
    lines.append("")
    lines.append("    val pets: List<PetSpec> = listOf(")
    for pet in companions["pets"]:
        sprite = ", ".join(f'"{esc(r)}"' for r in pet["sprite"])
        lines.append(
            f'        PetSpec({pet["id"]}, "{esc(pet["key"])}", "{esc(pet["name"])}", "{esc(pet["species"])}", "{esc(pet["description"])}", listOf({sprite})),'
        )
    lines.append("    )")
    lines.append("")
    lines.append("    val ledGlyphs: Map<Char, List<String>> = mapOf(")
    for ch, rows in glyphs["glyphs"].items():
        row_list = ", ".join(f'"{esc(r)}"' for r in rows)
        ch_lit = "\\'" if ch == "'" else esc(ch)
        lines.append(f"        '{ch_lit}' to listOf({row_list}),")
    lines.append("    )")
    lines.append("")
    lines.append(
        "    val sunSprite: List<String> = listOf("
        + ", ".join(f'"{esc(r)}"' for r in glyphs["sun_sprite"])
        + ")"
    )
    lines.append("")
    lines.append("    object DesignTokens {")
    for name, pair in tokens["adaptive"].items():
        camel = "".join(
            part.capitalize() if i > 0 else part
            for i, part in enumerate(name.split("_"))
        )
        lines.append(
            f"        val {camel} = AdaptiveColor(0xFF{hex_int(pair['light']):06X}L, 0xFF{hex_int(pair['dark']):06X}L)"
        )
    for name, raw in tokens["fixed"].items():
        camel = "".join(
            part.capitalize() if i > 0 else part
            for i, part in enumerate(name.split("_"))
        )
        lines.append(f"        const val {camel}: Long = 0xFF{hex_int(raw):06X}L")
    lines.append("    }")
    lines.append("")
    lines.append('    fun helpTopics(phoneName: String = "Android phone"): List<HelpTopicSpec> = listOf(')
    for topic in help_topics["topics"]:
        steps = ", ".join(
            f'"{esc(s)}".replace("{{phone}}", phoneName)' for s in topic["steps"]
        )
        hw = "true" if topic["show_hardware_buttons"] else "false"
        lines.append(
            f'        HelpTopicSpec("{esc(topic["id"])}", "{esc(topic["icon"])}", "{esc(topic["title"])}", "{esc(topic["subtitle"])}", listOf({steps}), {hw}),'
        )
    lines.append("    )")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Fail if generated files differ")
    args = parser.parse_args()

    schema = load_json("schema.json")
    timezones = load_json("timezones.json")
    tokens = load_json("design_tokens.json")
    glyphs = load_json("led_glyphs.json")
    companions = load_json("companions.json")
    help_topics = load_json("help_topics.json")

    swift_content = generate_swift(schema, timezones, tokens, glyphs, companions, help_topics)
    kotlin_content = generate_kotlin(schema, timezones, tokens, glyphs, companions, help_topics)

    header = (
        "// Generated by scripts/generate_companion_spec.py. Do not edit.\n"
        "#pragma once\n"
        f'constexpr char BleSchemaFingerprint[] = "{ble_fingerprint(schema)}";\n'
    )
    targets = [(SWIFT_OUT, swift_content), (KOTLIN_OUT, kotlin_content),
               (ROOT / "include" / "ble_schema_fingerprint.h", header)]
    if args.check:
        stale = []
        for path, expected in targets:
            if not path.exists() or path.read_text(encoding="utf-8") != expected:
                stale.append(str(path.relative_to(ROOT)))
        if stale:
            print("Stale generated companion specs:", ", ".join(stale), file=sys.stderr)
            return 1
        print("Companion specs are in sync across JSON, firmware, Swift, and Kotlin.")
        return 0

    for path, content in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        print(f"Wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
