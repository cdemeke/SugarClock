#pragma once
inline unsigned long handshake_limit=120; // Seconds, the library's default.
struct WiFiClientSecure {
    WiFiClientSecure() {handshake_limit=120;}
    void setInsecure() {}
    void setCACert(const char*) {}
    void setTimeout(int) {}
    void setHandshakeTimeout(unsigned long seconds) {handshake_limit=seconds;}
};
