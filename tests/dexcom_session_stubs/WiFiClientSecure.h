#pragma once
struct WiFiClientSecure {
    void setInsecure() {}
    void setCACert(const char*) {}
    void setTimeout(int) {}
    void setHandshakeTimeout(unsigned long) {}
};
