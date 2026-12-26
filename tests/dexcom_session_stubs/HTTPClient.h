#pragma once
#include <Arduino.h>
#include "WiFiClientSecure.h"
#define HTTP_CODE_OK 200
#define HTTPC_ERROR_CONNECTION_REFUSED (-1)
#define HTTPC_ERROR_READ_TIMEOUT (-11)
int fake_server(const char* url,const char* body,String& response);
class HTTPClient {
    String url,response;
public:
    bool begin(WiFiClientSecure&,const char* value) {url=value;return true;}
    void setTimeout(int) {}
    void addHeader(const char*,const char*) {}
    int GET() {return fake_server(url.c_str(),"",response);}
    int POST(const String& body) {return fake_server(url.c_str(),body.c_str(),response);}
    String getString() {return response;}
    void end() {}
};
