#include "display.h"
#include "FastLED.h"
#include <cassert>
#include <initializer_list>
static unsigned long now=0;
unsigned long millis() {return now;}
FakeLEDs FastLED;
static bool enabled=true,suspended=false,secure=false,admission=true;
static bool updating=false,buzzing=false,urgent=false;
static uint32_t passkeyUntil=0,passkey=123456,identifyUntil=0;
static char identity[20]="DC20F8319D48";
struct Reading {bool valid=true;int glucose=100;} reading;
struct Config {bool glucose_enabled=true;int thresh_urgent_low=55,thresh_urgent_high=300;} cfg;
bool windowOpen() {return admission;}
static unsigned priorityChecks=0;
static void (*duringLowCheck)()=nullptr;
bool ota_is_busy() {++priorityChecks;return updating;}
bool buzzer_is_active() {++priorityChecks;return buzzing;}
bool notify_is_urgent() {++priorityChecks;return urgent;}
static bool stale=false;
bool engine_urgent_low_active() {
 ++priorityChecks;
 if(duringLowCheck) duringLowCheck();
 return cfg.glucose_enabled && reading.valid && !stale && reading.glucose<cfg.thresh_urgent_low;
}
// The test runner supplies the actual renderer body from ble_manager.cpp.
#include "ble_render.inc"
static void frame(char expected) {
 int before=FastLED.shows;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();
 ble_render();assert(FastLED.shows==before);
 display_end_frame();assert(FastLED.shows==before+1);
 assert(FastLED.last[3].r==expected);
}
int main() {
 display_init();
 for(auto t:{0UL,600UL,1500UL,3999UL,4000UL}) {now=t;frame('P');}
 assert(display_get_brightness()==40);
 suspended=true;enabled=false;frame('W');enabled=true;suspended=false;
 admission=false;frame('G');admission=true;
 secure=true;frame('G');secure=false;
 updating=true;frame('G');updating=false;
 buzzing=true;frame('G');buzzing=false;
 urgent=true;frame('G');urgent=false;
 reading.glucose=40;frame('G');stale=true;frame('P');stale=false;reading.glucose=350;frame('P');reading.glucose=100;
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

 // Idle passes leave the entire foreground frame alone, even with expired markers.
 const auto foreground=FastLED;
 priorityChecks=0;
 passkeyUntil=now-1;
 ble_render();
 assert(passkeyUntil==now-1 && identifyUntil==now);
 passkeyUntil=identifyUntil=0;
 for(int i=0;i<60000;++i) ble_render();
 assert(priorityChecks==0 && FastLED.shows==foreground.shows);

 // A live deadline across rollover must reach every guard. It may expire or
 // be canceled while checking glucose, before the renderer chooses an overlay.
 auto checkCanceled=[&](void (*cancel)()) {
  priorityChecks=0;
  duringLowCheck=cancel;
  ble_render();
  duringLowCheck=nullptr;
  assert(priorityChecks==4 && FastLED.shows==foreground.shows);
  assert(FastLED.brightness==foreground.brightness);
  assert(memcmp(FastLED.last,foreground.last,sizeof(FastLED.last))==0);
 };
 now=UINT32_MAX;passkeyUntil=1;
 checkCanceled([] {passkeyUntil=0;});
 passkeyUntil=1;
 checkCanceled([] {now=1;});
 identifyUntil=now+1;
 checkCanceled([] {now=identifyUntil;});
 admission=true;
 checkCanceled([] {admission=false;});
}
