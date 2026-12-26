#include "ble_schema_fingerprint.h"
#include "config_patch.h"
#include <cassert>
#include <iostream>
#include <string>

static void schema(JsonDocument& in, JsonDocument& out) {
    const char* op = "schema.get";
    out["v"] = 1;
    out["id"] = 1;
    out["state"] = "applied";
    #include "ble_schema_match.inc"
}

int main() {
    JsonDocument in, out, pages;
    in["page"] = 0;
    in["known"] = BleSchemaFingerprint;
    schema(in, out);
    assert(!out.overflowed() && out.size() == 4 && out["profile"] == BleSchemaFingerprint);

    // Old phones omit known. Assemble the real wire pages in their original order.
    in.remove("known");
    auto all = pages.to<JsonArray>();
    for (int page = 0; ; ++page) {
        assert(page <= 10);
        in["page"] = page;
        out.clear();
        schema(in, out);
        assert(!out.overflowed() && out.size() == 5 && out["more"].is<bool>());
        auto fields = out["fields"].as<JsonArrayConst>();
        assert(!fields.isNull() && fields.size() <= 16);
        for (auto field : fields) assert(all.add(field));
        if (!out["more"].as<bool>()) break;
    }
    assert(!pages.overflowed());
    serializeJson(pages, std::cout);

    for (const char* page : {"1", "false", "\"0\"", "null"}) {
        assert(!deserializeJson(in, std::string("{\"page\":") + page + "}"));
        in["known"] = BleSchemaFingerprint;
        out.clear();
        schema(in, out);
        assert(out["fields"].is<JsonArray>() && out["profile"].isNull());
    }
    in.clear();
    in["known"] = BleSchemaFingerprint;
    out.clear();
    schema(in, out);
    assert(out["fields"].is<JsonArray>());
    in["page"] = 0;
    const std::string fingerprint = BleSchemaFingerprint;
    for (const auto& known : {std::string(), fingerprint.substr(1), fingerprint + "0",
                              fingerprint + std::string("\0x", 2)}) {
        in["known"] = known;
        out.clear();
        schema(in, out);
        assert(out["fields"].size() == 16 && out["more"] == true && out["profile"].isNull());
    }
}
