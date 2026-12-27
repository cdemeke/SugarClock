#include "display.h"
#include "FastLED_NeoMatrix.h"
#include <cassert>
#include <atomic>
static unsigned long now=0;
unsigned long millis() {return now;}
FakeLEDs FastLED;
static bool enabled=true,suspended=false,secure=false,admission=true;
static bool updating=false,buzzing=false,urgent=false;
static uint32_t passkeyUntil=0,identifyUntil=0;
static std::atomic<uint32_t> passkey{123456};
static std::atomic<bool> passkeyChanged{false};
static char identity[20]="DC20F8319D48";
struct Reading {bool valid=true;int glucose=100;} reading;
struct Config {bool glucose_enabled=true;int thresh_urgent_low=55,thresh_urgent_high=300;} cfg;
bool windowOpen() {return admission;}
bool ota_is_busy() {return updating;}
bool buzzer_is_active() {return buzzing;}
bool notify_is_urgent() {return urgent;}
static bool stale=false;
bool engine_urgent_low_active() {return cfg.glucose_enabled && reading.valid && !stale && reading.glucose<cfg.thresh_urgent_low;}
// The test runner supplies the actual renderer body from ble_manager.cpp.
#include "ble_render.inc"
static void frame(char expected, bool transfer=true) {
 int before=FastLED.shows;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();
 ble_render();assert(FastLED.shows==before);
 display_end_frame();assert(FastLED.shows==before+int(transfer));
 assert(FastLED.last[3].r==expected);
}
static void test_overlay_reuse() {
 auto submit=[] {
  display_begin_frame();
  ble_render();
  display_end_frame();
 };
 auto& clears=FastLED_NeoMatrix::clears;
 const unsigned start=clears;
 const int before=FastLED.shows;
 passkeyUntil=30000;
 FastLED.drops_remaining=2;
 for(now=0;now<26;++now) submit();
 assert(clears==start+1 && FastLED.shows==before+2);
 assert(FastLED.drops_remaining==0);
 for(auto pixel:FastLED.last) assert(!pixel.r);
 submit(); // The delayed retry at 26 ms reaches the panel without redrawing.
 assert(FastLED.shows==before+3 && clears==start+1);
 const auto first=FastLED;
 assert(!display_request_frame().ready);
 for(;now<601;++now) submit();
 assert(display_request_frame().ready && FastLED.shows==before+3);
 DisplayFrame frame;
 display_copy_frame(frame);
 for(int i=0;i<256;++i) {
  int wired=(i/32)%2 ? (i^31) : i;
  assert(frame.rgb[3*i]==first.last[wired].r);
 }
 submit(); // 600 ms after the first repeat.
 assert(clears==start+1 && FastLED.shows==before+4);
 display_set_brightness(100);
 display_set_transition_level(0);
 submit();
 assert(clears==start+1 && FastLED.brightness==100);

 // A replacement can arrive in the same millisecond with the same deadline.
 passkey=0;
 passkeyChanged=true;
 submit();
 assert(!passkeyChanged && clears==start+2);
 assert(memcmp(first.last,FastLED.last,sizeof(first.last))!=0);
 const auto replacement=FastLED;
 // A writer need not clear or submit its pixels. Force a transfer to inspect
 // the actual buffer even when the final image should match the last one.
 auto overwrite=[&](void (*draw)()) {
  draw();
  unsigned previous=clears;
  display_begin_frame();
  display_show(true);
  ble_render();
  display_end_frame();
  assert(clears==previous+1);
  assert(memcmp(replacement.last,FastLED.last,sizeof(replacement.last))==0);
 };
 overwrite([] {display_clear();});
 overwrite([] {display_draw_pixel(31,7,123);});
 overwrite([] {display_draw_text("OTA",0,0,1);});
 overwrite([] {display_draw_text_scrolled("HELLO",0,1,32);});
 overwrite([] {display_draw_trend(2,0,0,123);});
 overwrite([] {display_draw_bar(50,100,123);});
 overwrite([] {display_draw_glucose(100,123,false);});

 // Priority and expiry must be reconsidered even without a foreground draw.
 identifyUntil=now+100;
 passkeyUntil=now;
 submit();
 assert(FastLED.last[7].r=='H');
 now=identifyUntil;
 submit();
 assert(FastLED.last[3].r=='P');
 enabled=false;suspended=true;
 submit();
 assert(FastLED.last[3].r=='W');
 enabled=true;suspended=false;
 now=4500;
 submit();
 assert(FastLED.last[3].r==0);
 unsigned identityClears=clears;
 submit();
 assert(clears==identityClears);
 passkey=123456;
 passkeyUntil=identifyUntil=0;
 display_set_brightness(40);
}
int main() {
 display_init();
 test_overlay_reuse();
 // PAIR repeats at 1 and 26. The extra attempt leaves the 601 ms refresh intact.
 for(now=0;now<4000;++now) frame('P',now==0 || now==26 || now%600==1);
 frame('P',false);
 assert(display_get_brightness()==40);
 suspended=true;enabled=false;frame('W');enabled=true;suspended=false;
 admission=false;frame('G');admission=true;
 secure=true;frame('G');secure=false;
 updating=true;frame('G',false);updating=false;
 buzzing=true;frame('G',false);buzzing=false;
 urgent=true;frame('G',false);urgent=false;
 reading.glucose=40;frame('G',false);stale=true;frame('P');stale=false;reading.glucose=350;frame('P');reading.glucose=100;
 enabled=false;frame('G');enabled=true;
 passkeyUntil=now+30000;
 display_begin_frame();display_clear();display_show();ble_render();display_end_frame();
 assert(FastLED.last[3].r==0); // Code pixels replace all normal/admission text.
 int lit=0;for(auto pixel:FastLED.last)if(pixel.r)++lit;assert(lit>0);
 // Urgent high still shows the passkey; urgent low still preempts it.
 reading.glucose=350;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();ble_render();display_end_frame();
 assert(FastLED.last[3].r==0);
 lit=0;for(auto pixel:FastLED.last)if(pixel.r)++lit;assert(lit>0);
 reading.glucose=40;frame('G');reading.glucose=100;
 now=passkeyUntil;frame('P'); // Expired passkey is never left visible.
 // Periodically shows the 6-char device suffix during open pairing.
 now=5000;
 display_begin_frame();display_clear();display_show();ble_render();display_end_frame();
 assert(FastLED.last[3].r==0);
 lit=0;for(auto pixel:FastLED.last)if(pixel.r)++lit;assert(lit>0);
 // Identify shows HI! even during open pairing admission, while yielding to passkeys and urgent glucose.
 passkeyUntil=0;admission=true;now=100;identifyUntil=now+3000;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();ble_render();display_end_frame();
 assert(FastLED.last[7].r=='H');
 passkeyUntil=now+30000;
 display_begin_frame();display_clear();display_show();ble_render();display_end_frame();
 assert(FastLED.last[7].r!='H');
 passkeyUntil=0;admission=false;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();ble_render();display_end_frame();
 assert(FastLED.last[7].r=='H');
 reading.glucose=40;frame('G');reading.glucose=100;
 now=identifyUntil;frame('G');
}
