#pragma once
#include <cstdint>
#include <cstring>
struct IPAddress {
    uint8_t bytes[4];
    IPAddress(uint8_t a=1, uint8_t b=1, uint8_t c=1, uint8_t d=1) : bytes{a,b,c,d} {}
    uint8_t operator[](int i) const { return bytes[i]; }
    bool operator==(const IPAddress& other) const {
        return memcmp(bytes, other.bytes, sizeof(bytes)) == 0;
    }
};
struct TestWiFi {
    IPAddress ip;
    IPAddress localIP() const { return ip; }
};
static TestWiFi WiFi;
