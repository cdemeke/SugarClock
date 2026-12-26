#pragma once
#include <Arduino.h>
#include "WiFiClientSecure.h"
#define HTTP_CODE_OK 200
#define HTTPC_ERROR_CONNECTION_REFUSED (-1)
#define HTTPC_ERROR_READ_TIMEOUT (-11)
int scripted_request(const String& url,String& response);
extern bool scripted_begin;
class HTTPClient {
    String url,response;
public:
    bool begin(WiFiClientSecure&,const char* value) {url=value;return scripted_begin;}
    void setTimeout(int) {}
    void addHeader(const char*,const char*) {}
    int GET() {return scripted_request(url,response);}
    int POST(const String&) {return scripted_request(url,response);}
    String getString() {return response;}
    void end() {}
};
