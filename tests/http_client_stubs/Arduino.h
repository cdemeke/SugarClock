#pragma once
#include <algorithm>
#include <climits>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
using std::max;
using std::min;
// The parts of Arduino's String that http_client.cpp and ArduinoJson use.
// Private inheritance: a visible const_iterator would make ArduinoJson ambiguous.
class String:private std::string {
public:
    using std::string::c_str;using std::string::length;
    String()=default;
    String(const char* s):std::string(s ? s:"") {}
    String& operator=(const char* s) {assign(s ? s:"");return *this;}
    bool operator==(const char* s) const {return !strcmp(c_str(),s);}
    bool concat(const char* s) {append(s);return true;}
    bool contains(const char* s) const {return find(s)!=npos;}
    void trim() {while(!empty() && isspace(back())) pop_back();}
    void replace(const char* from,const char* to) {
        for(size_t at=0;(at=find(from,at))!=npos;at+=strlen(to)) std::string::replace(at,strlen(from),to);
    }
};
class StringSumHelper:public String {};
#define ARDUINOJSON_ENABLE_ARDUINO_STRING 1
unsigned long millis();
long random(long low,long high);
struct TestSerial {
    template<typename... Args> void printf(const char*,Args...) {}
    void println(const char*) {}
};
static TestSerial Serial;
struct TestESP {unsigned getFreeHeap() {return 0;} unsigned getMinFreeHeap() {return 0;}};
static TestESP ESP;
typedef void* TaskHandle_t;
constexpr int pdPASS=1;
int xTaskCreate(void (*task)(void*),const char*,int,void* parameter,int,TaskHandle_t*);
inline void vTaskDelete(TaskHandle_t) {}
inline unsigned uxTaskGetStackHighWaterMark(TaskHandle_t) {return 0;}
typedef int portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED 0
#define portENTER_CRITICAL(mux) (void)(mux)
#define portEXIT_CRITICAL(mux) (void)(mux)
