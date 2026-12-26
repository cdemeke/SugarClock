#pragma once
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
unsigned long millis();
struct String {
    std::string value;
    String(const char* s = "") : value(s ? s : "") {}
    size_t length() const { return value.size(); }
    const char* c_str() const { return value.c_str(); }
    bool equals(const char* other) const { return value == other; }
};
struct SerialStub {
    template <class... Args> void printf(const char*, Args...) {}
    void println(const char*) {}
};
static SerialStub Serial;
