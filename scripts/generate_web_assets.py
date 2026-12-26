#!/usr/bin/env python3
import os
import gzip
import hashlib
import re

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_WWW_DIR = os.path.join(ROOT_DIR, "data", "www")
INCLUDE_DIR = os.path.join(ROOT_DIR, "include")
SRC_DIR = os.path.join(ROOT_DIR, "src")

MIME_MAP = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ico": "image/x-icon",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
}

def sanitize_ident(name):
    return re.sub(r'[^a-zA-Z0-9_]', '_', name)

def deterministic_gzip(data):
    compressed = bytearray(gzip.compress(data, compresslevel=9, mtime=0))
    # Python 3.11 delegates mtime=0 compression to zlib, whose gzip OS byte
    # varies by platform (3 on Linux, 255 on macOS). RFC 1952 allows 255 for
    # an unknown OS, so normalize it to keep generated firmware byte-identical.
    compressed[9] = 255
    return bytes(compressed)

def encode_asset(data):
    compressed = deterministic_gzip(data)
    return (compressed, "gzip") if len(compressed) < len(data) else (data, None)

# A double-quoted src/href naming a file beside the page: "style.css", "/logo.png".
ASSET_REF = re.compile(rb'(\b(?:src|href)="/?([A-Za-z0-9_-]+\.(?:css|js|png)))"')

def fingerprint_html(html, etags):
    """Add ?v=<etag> to local assets, so a changed file always has a new URL."""
    def add(match):
        etag = etags.get("/" + match[2].decode())
        return match[1] + b"?v=" + etag.encode() + b'"' if etag else match[0]
    return ASSET_REF.sub(add, html)

def generate_web_assets():
    if not os.path.exists(DATA_WWW_DIR):
        print(f"Warning: {DATA_WWW_DIR} does not exist.")
        return

    assets = []
    # Translation catalogs are served by sugarclock.com, not embedded here.
    sources = [(DATA_WWW_DIR, "/")]
    for source_dir, prefix in sources:
        for root, directories, files in os.walk(source_dir):
            directories.sort()
            for f in sorted(files):
                if f.startswith('.'):
                    continue
                full_path = os.path.join(root, f)
                rel_path = prefix + os.path.relpath(full_path, source_dir).replace(os.sep, "/")
                ext = os.path.splitext(f)[1].lower()
                mime = MIME_MAP.get(ext, "application/octet-stream")

                with open(full_path, "rb") as fp:
                    raw_data = fp.read()
                ident = "asset_" + sanitize_ident(rel_path.lstrip("/")) + "_data"

                assets.append({
                    "rel_path": rel_path,
                    "ident": ident,
                    "mime": mime,
                    "raw": raw_data
                })

    # Pages go last: they embed the tags of the final css, js and png bytes.
    etags = {}
    for a in sorted(assets, key=lambda a: a["rel_path"].endswith(".html")):
        if a["rel_path"].endswith(".html"):
            a["raw"] = fingerprint_html(a["raw"], etags)
        # mtime=0 makes identical source assets produce byte-identical
        # firmware. SHA-256 is also used for the cache tag so MD5 is not
        # present anywhere in the OTA implementation.
        a["data"], a["encoding"] = encode_asset(a["raw"])
        a["etag"] = etags[a["rel_path"]] = hashlib.sha256(a["data"]).hexdigest()[:16]

    # Generate header
    header_content = """#ifndef WEB_ASSETS_H
#define WEB_ASSETS_H

#include <stdint.h>
#include <stddef.h>

struct WebAsset {
    const char* path;
    const uint8_t* data;
    size_t size;
    const char* mime_type;
    const char* etag;
    const char* content_encoding;
};

const WebAsset* find_web_asset(const char* path);
size_t get_web_assets_count();
const WebAsset* get_web_asset_at(size_t index);

#endif // WEB_ASSETS_H
"""

    # Generate source
    cpp_lines = [
        '#include "web_assets.h"',
        '#include <pgmspace.h>',
        '#include <string.h>',
        '',
        '// Generated web assets; gzip only when smaller than the original',
    ]

    for a in assets:
        cpp_lines.append(f'// {a["rel_path"]} (raw {len(a["raw"])} bytes, stored {len(a["data"])} bytes, {a["encoding"] or "identity"})')
        cpp_lines.append(f'static const uint8_t {a["ident"]}[] PROGMEM = {{')
        bytes_hex = [f'0x{b:02x}' for b in a["data"]]
        for i in range(0, len(bytes_hex), 16):
            chunk = ", ".join(bytes_hex[i:i+16])
            if i + 16 < len(bytes_hex):
                chunk += ","
            cpp_lines.append("    " + chunk)
        cpp_lines.append("};\n")

    cpp_lines.append("static const WebAsset WEB_ASSETS[] = {")
    for a in assets:
        encoding = '"gzip"' if a["encoding"] else 'nullptr'
        cpp_lines.append(f'    {{ "{a["rel_path"]}", {a["ident"]}, {len(a["data"])}, "{a["mime"]}", "{a["etag"]}", {encoding} }},')
        if a["rel_path"] == "/index.html":
            # Also map root "/" to index.html
            cpp_lines.append(f'    {{ "/", {a["ident"]}, {len(a["data"])}, "{a["mime"]}", "{a["etag"]}", {encoding} }},')
    cpp_lines.append("};\n")

    cpp_lines.append("static const size_t WEB_ASSETS_COUNT = sizeof(WEB_ASSETS) / sizeof(WEB_ASSETS[0]);\n")

    cpp_lines.append("""const WebAsset* find_web_asset(const char* path) {
    if (!path) return nullptr;
    for (size_t i = 0; i < WEB_ASSETS_COUNT; i++) {
        if (strcmp(WEB_ASSETS[i].path, path) == 0) {
            return &WEB_ASSETS[i];
        }
    }
    return nullptr;
}

size_t get_web_assets_count() {
    return WEB_ASSETS_COUNT;
}

const WebAsset* get_web_asset_at(size_t index) {
    if (index < WEB_ASSETS_COUNT) {
        return &WEB_ASSETS[index];
    }
    return nullptr;
}
""")

    os.makedirs(INCLUDE_DIR, exist_ok=True)
    os.makedirs(SRC_DIR, exist_ok=True)

    header_path = os.path.join(INCLUDE_DIR, "web_assets.h")
    src_path = os.path.join(SRC_DIR, "web_assets.cpp")
    src_content = "\n".join(cpp_lines)

    if not os.path.exists(header_path) or open(header_path, "r").read() != header_content:
        with open(header_path, "w") as fp:
            fp.write(header_content)

    if not os.path.exists(src_path) or open(src_path, "r").read() != src_content:
        with open(src_path, "w") as fp:
            fp.write(src_content)

    print(f"Generated web assets from {len(assets)} files in {DATA_WWW_DIR}")

if __name__ == "__main__":
    generate_web_assets()
