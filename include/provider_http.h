#pragma once

#ifdef ARDUINO_ARCH_ESP32
#include <HTTPClient.h>

// Only the glucose and weather workers use this adapter. Requests, including
// TLS setup and response headers, still go directly through HTTPClient.
class ProviderHTTPClient : public HTTPClient {
public:
    String getString();
};
#else
// Host scheduler fixtures supply complete, scripted responses.
using ProviderHTTPClient = HTTPClient;
#endif
