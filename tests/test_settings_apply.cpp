#include <cassert>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <atomic>
#include "config_manager.h"
#include "config_patch.h"
#include "config_transaction.h"

AppConfig active={},committed={};
int failure=0,rebuilds=0,refreshes=0,networkRefreshes=0,brightness=-1;
bool displayedTime=false;
void config_lock() {}
void config_unlock() {}
AppConfig& config_get() {return active;}
bool config_save() {
    auto outcome=config_transaction([] {return failure!=1;},[] {return failure!=2;},[] {return failure!=3;});
    if(outcome==ConfigCommit::Rejected) active=committed;
    if(outcome!=ConfigCommit::Rejected) committed=active;
    return outcome==ConfigCommit::Saved;
}
void http_configuration_changed() {++refreshes;}
void netcheck_configuration_changed() {++networkRefreshes;}
unsigned weatherRefreshes=0,newCities=0;
void weather_settings_changed(bool newCity,bool fetch) {weatherRefreshes+=fetch;newCities+=newCity;}
void engine_rebuild_toggle_order() {++rebuilds;displayedTime=active.time_display_enabled;}
void display_set_brightness(int value) {brightness=value;}
bool rtc_available=false;
std::atomic<bool> rtc_timezone_update_pending{false};
bool time_is_available() {return true;}
#include "time_timezone.inc"
#include "settings_apply.inc"
int main() {
    for(failure=0;failure<4;++failure) {
        active={};active.brightness=20;active.glucose_enabled=true;strcpy(active.timezone,"UTC0");committed=active;
        AppConfig candidate=active;candidate.brightness=80;candidate.time_display_enabled=true;candidate.glucose_enabled=false;strcpy(candidate.timezone,"EST5");
        candidate.weather_enabled=true;strcpy(candidate.weather_city,"Paris,FR");strcpy(candidate.weather_api_key,"key");
        weatherRefreshes=newCities=0;
        rebuilds=refreshes=networkRefreshes=0;brightness=-1;
        assert(settings_apply(candidate)==(failure==0));
        bool rejected=failure==1;
        assert(active.brightness==(rejected?20:80));
        assert(brightness==active.brightness);
        assert(displayedTime==active.time_display_enabled);
        assert(strcmp(getenv("TZ"),active.timezone)==0);
        assert(rebuilds==1 && refreshes==1 && networkRefreshes==1);
        // Weather follows the settings that were kept, not the ones requested.
        assert(weatherRefreshes==unsigned(!rejected) && newCities==unsigned(!rejected));
    }
    // A successful cosmetic edit must not provoke an extra provider fetch.
    failure=0;refreshes=networkRefreshes=0;AppConfig candidate=active;candidate.brightness=40;
    assert(settings_apply(candidate));assert(refreshes==0 && networkRefreshes==0);

    // A saved zone change changes local time immediately without changing UTC.
    rtc_available=true;
    const time_t epoch=1796040000;
    candidate=active;strcpy(candidate.timezone,"UTC0");
    assert(settings_apply(candidate));
    struct tm utc={},eastern={};localtime_r(&epoch,&utc);
    rtc_timezone_update_pending.store(false);
    strcpy(candidate.timezone,"EST5EDT,M3.2.0,M11.1.0");
    assert(settings_apply(candidate));localtime_r(&epoch,&eastern);
    assert((utc.tm_hour-eastern.tm_hour+24)%24==5);
    assert(mktime(&eastern)==epoch);
    assert(rtc_timezone_update_pending.exchange(false));
    assert(settings_apply(candidate));assert(!rtc_timezone_update_pending.load());
    // On an offline boot the configured zone is set before RTC mktime().
    rtc_available=false;unsetenv("TZ");tzset();time_apply_timezone();
    eastern.tm_isdst=-1;assert(mktime(&eastern)==epoch);
}
