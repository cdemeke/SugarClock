#pragma once
#include <cassert>
#include <cstdint>
#include <cstring>

struct TestWire {
    bool present = false;
    uint8_t registers[7] = {};
    uint8_t packet[8] = {};
    unsigned index = 0, writes = 0;

    void begin(int, int) {}
    void beginTransmission(int address) { assert(address == 0x68); index = 0; }
    void write(uint8_t byte) { assert(index < sizeof(packet)); packet[index++] = byte; }
    int endTransmission() {
        if (!present) return 1;
        if (index == sizeof(packet)) {
            assert(packet[0] == 0);
            memcpy(registers, packet + 1, sizeof(registers));
            ++writes;
        }
        return 0;
    }
    void requestFrom(int, int) { index = 0; }
    int available() { return sizeof(registers) - index; }
    int read() { assert(available() > 0); return registers[index++]; }
};
static TestWire Wire;
