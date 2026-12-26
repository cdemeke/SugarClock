#include "config_patch.h"
#include <cassert>
#include <cstdlib>
#include <string>

// One default ArduinoJson pool on the 64-bit host. No field strings should need copies.
struct PageBudget : ArduinoJson::Allocator {
    size_t allocations = 0;
    void* allocate(size_t n) override {
        return ++allocations == 1 && n <= 4096 ? malloc(n) : nullptr;
    }
    void* reallocate(void*, size_t) override { return nullptr; }
    void deallocate(void* p) override { free(p); }
};

static void getSchema(JsonDocument& in, JsonDocument& out) {
    out["v"] = 1;
    out["id"] = 1;
    out["state"] = "applied";
    #include "ble_schema.inc"
}

static std::string json(JsonVariantConst value) {
    std::string s;
    serializeJson(value, s);
    return s;
}

int main() {
    JsonDocument full;
    config_schema(full.to<JsonArray>());
    assert(!full.overflowed() && full.size() == 79);
    for (JsonObjectConst field : full.as<JsonArrayConst>()) {
        const char* key = field["key"];
        assert(strncmp(key, "wifi_", 5) && strcmp(key, "ambient_creature"));
    }

    // Include a missing page, a retry, the short last page and valid empty pages.
    for (int page : {-1, 0, 1, 2, 1, 3, 4, 5, 6, 7, 8, 9, 10}) {
        JsonDocument in;
        if (page >= 0) in["page"] = page;
        PageBudget budget;
        JsonDocument out(&budget);
        getSchema(in, out);
        assert(!out.overflowed() && budget.allocations == 1);
        JsonDocument expected;
        auto fields = expected.to<JsonArray>();
        size_t start = page < 0 ? 0 : page * 16;
        for (size_t i = start; i < start + 16 && i < full.size(); ++i)
            fields.add(full[i]);
        assert(json(out["fields"]) == json(fields));
        assert(out["more"].is<bool>() && out["more"].as<bool>() == (start + 16 < full.size()));
        assert(out["error"].isNull());
    }

    for (const char* page : {"-1", "11", "-2147483648", "2147483647", "-2147483649",
                             "4294967296", "18446744073709551615", "-1e100", "1e100"}) {
        JsonDocument in, out;
        assert(!deserializeJson(in, std::string("{\"page\":") + page + "}"));
        getSchema(in, out);
        assert(out["error"] == "invalid_page");
        assert(out["fields"].isNull() && out["more"].isNull());
    }
}
