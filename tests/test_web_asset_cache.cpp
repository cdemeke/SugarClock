// Runs the real asset routes from src/web_server.cpp against the real embedded
// assets in src/web_assets.cpp.
#include <cassert>
#include <cstdio>
#include <cstring>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include "web_assets.h"

using String = std::string;
enum { HTTP_GET };

struct Value {
    String text;
    const String& value() const { return text; }
};

struct AsyncWebServerResponse {
    int code = 200;
    const WebAsset* asset = nullptr;
    std::map<String, String> headers;
    void addHeader(const char* name, const char* value) {
        assert(headers.emplace(name, value).second);
    }
};

struct FlashAssetResponse : AsyncWebServerResponse {
    explicit FlashAssetResponse(const WebAsset& served) { asset = &served; }
};

struct AsyncWebServerRequest {
    std::map<String, Value> params, request_headers;
    std::unique_ptr<AsyncWebServerResponse> sent;
    bool hasParam(const char* name) const { return params.count(name); }
    const Value* getParam(const char* name) const { return &params.at(name); }
    bool hasHeader(const char* name) const { return request_headers.count(name); }
    const Value* getHeader(const char* name) const { return &request_headers.at(name); }
    AsyncWebServerResponse* beginResponse(int code) {
        auto* response = new AsyncWebServerResponse;
        response->code = code;
        return response;
    }
    void send(AsyncWebServerResponse* response) {
        assert(!sent);
        sent.reset(response);
    }
};

static struct {
    std::map<String, std::function<void(AsyncWebServerRequest*)>> routes;
    void on(const char* path, int, std::function<void(AsyncWebServerRequest*)> handler) {
        routes[path] = handler;
    }
} server;

static void register_assets() {
#include "asset_routes.inc"
}

// Null version or tag means the browser did not send one.
static std::unique_ptr<AsyncWebServerResponse> get(const char* path, const char* version, const char* tag) {
    AsyncWebServerRequest request;
    if (version) request.params["v"] = {version};
    if (tag) request.request_headers["If-None-Match"] = {tag};
    server.routes.at(path)(&request);
    assert(request.sent);
    return std::move(request.sent);
}

int main() {
    register_assets();
    assert(get_web_assets_count() > 0);
    const String forever = "max-age=31536000, immutable";
    for (size_t i = 0; i < get_web_assets_count(); ++i) {
        const WebAsset* asset = get_web_asset_at(i);

        // Unversioned URLs, which includes every page, always revalidate.
        auto plain = get(asset->path, nullptr, nullptr);
        assert(plain->code == 200 && plain->asset == asset);
        assert(plain->headers.at("Cache-Control") == "no-cache");
        assert(plain->headers.at("ETag") == asset->etag);
        auto unchanged = get(asset->path, nullptr, asset->etag);
        assert(unchanged->code == 304 && unchanged->headers.at("Cache-Control") == "no-cache");

        // The current fingerprint is permanent, and a 304 must not undo that.
        auto current = get(asset->path, asset->etag, nullptr);
        assert(current->code == 200 && current->asset == asset);
        assert(current->headers.at("Cache-Control") == forever);
        auto confirmed = get(asset->path, asset->etag, asset->etag);
        assert(confirmed->code == 304 && confirmed->headers.at("Cache-Control") == forever);

        // A tab from before an update gets the current bytes but may not keep
        // them under the old address, or a downgrade would show the wrong file.
        const String longer = String(asset->etag) + "0";
        const String shorter = String(asset->etag).substr(0, 15);
        for (const char* stale : {"0123456789abcdef", "", longer.c_str(), shorter.c_str()}) {
            auto old = get(asset->path, stale, nullptr);
            assert(old->code == 200 && old->asset == asset);
            assert(old->headers.at("Cache-Control") == "no-cache");
            assert(get(asset->path, stale, asset->etag)->headers.at("Cache-Control") == "no-cache");
        }
    }
    puts("asset cache rules passed");
}
