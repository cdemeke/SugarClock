import pathlib
import subprocess
import tempfile
import unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]

class ReviewRegressionTests(unittest.TestCase):
    def compile_run(self, tmp, test, extra=()):
        library=ROOT/'.pio/libdeps/esp32dev/ArduinoJson/src'
        if not library.exists():
            self.skipTest('Install pinned firmware dependencies first')
        exe=str(pathlib.Path(tmp)/test)
        subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-Iinclude','-I'+tmp,'-I'+str(library),'tests/'+test+'.cpp',*extra,'-o',exe],cwd=ROOT,check=True)
        subprocess.run([exe],check=True)

    def test_public_status_and_history_serialization(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = (ROOT / 'src/web_server.cpp').read_text()
            parts = [source[source.index('class SizedJsonResponse'):source.index('// Helper: convert')]]
            # The companion projection splits the public handler from dispatch.
            public = 'handle_public_status' if 'static void handle_public_status(' in source else 'handle_status'
            names = ['add_clock_reading'] if public == 'handle_public_status' else []
            for name in names + [public, 'handle_history']:
                start = source.index('static void ' + name + '(')
                parts.append(source[start:source.index('\n}', start) + 2])
            parts.append('#define PUBLIC_STATUS ' + public)
            (pathlib.Path(tmp) / 'public_json.inc').write_text('\n'.join(parts))
            self.compile_run(tmp, 'test_public_json', [
                '-O1', '-fsanitize=address,undefined', '-fsanitize-address-use-after-scope',
                '-fno-omit-frame-pointer'])

    def test_actual_settings_application_for_all_persistence_outcomes(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=(ROOT/'src/settings_apply.cpp').read_text()
            time_source=(ROOT/'src/time_engine.cpp').read_text()
            (pathlib.Path(tmp)/'time_timezone.inc').write_text(time_source[time_source.index('void time_apply_timezone()'):time_source.index('void time_init()')])
            (pathlib.Path(tmp)/'settings_apply.inc').write_text(source[source.index('bool settings_apply('):])
            self.compile_run(tmp,'test_settings_apply',['src/config_patch.cpp','src/libre_patient.cpp'])

    def test_actual_wifi_scan_and_ble_failure_responses(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=(ROOT/'src/wifi_manager.cpp').read_text()
            start=source[source.index('bool wifi_scan_start()'):source.index('// ---------------------------------------------------------------------------\n// Main loop')]
            poll=source[source.index('    // Async scan bookkeeping'):source.index('    // Deferred AP teardown')]
            (pathlib.Path(tmp)/'wifi_scan.inc').write_text(start+'\nvoid poll_scan() {\n'+poll+'}\n'+source[source.index('bool wifi_scan_failed()'):source.index('bool wifi_scan_in_progress()')])
            ble=(ROOT/'src/ble_manager.cpp').read_text()
            operations=ble[ble.index(' } else if(!strcmp(op,"wifi.scan"))'):ble.index(' } else if(!strcmp(op,"wifi.trial"))')]
            (pathlib.Path(tmp)/'ble_scan.inc').write_text('void execute_scan(const char* op,JsonDocument& out) {if(false) {\n'+operations+'}}\n')
            self.compile_run(tmp,'test_wifi_scan')

    def test_actual_web_body_handlers_bounds_isolation_and_erasure(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=(ROOT/'src/web_server.cpp').read_text()
            config=source[source.index('static void handle_post_config('):source.index('static String frame_etag')]
            wifi=source[source.index('// POST /api/wifi/connect'):source.index('// DELETE /api/wifi/ca')]
            (pathlib.Path(tmp)/'web_bodies.inc').write_text(config+'\n'+wifi)
            self.compile_run(tmp,'test_web_bodies',['src/config_patch.cpp','src/libre_patient.cpp','-fsanitize=address,undefined','-fno-omit-frame-pointer'])

    def test_http_exposes_real_durability_and_queued_update_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=(ROOT/'src/web_server.cpp').read_text()
            config=source[source.index('static void handle_get_config('):source.index('// POST /api/config (JSON body)')]
            ota=source[source.index('static void handle_ota_status('):source.index('static void send_ota_request_result(')]
            (pathlib.Path(tmp)/'http_evidence.inc').write_text(config+'\n'+ota)
            self.compile_run(tmp,'test_http_evidence')

    def test_web_ui_polling_endpoints_are_registered_with_matching_methods(self):
        routes=(ROOT/'src/web_server.cpp').read_text()
        for page in ['data/www/index.html','onboarding/TC001Setup/TC001Setup/Resources/WebUI/www/index.html']:
            ui=(ROOT/page).read_text()
            for path in ['/api/test/glucose/result','/api/test/weather/result']:
                self.assertIn("fetch('"+path+"')",ui)
                self.assertIn('server.on("'+path+'", HTTP_GET',routes)

    def test_forced_weather_fetch_is_queued_through_the_network_lease(self):
        source=(ROOT/'src/weather_client.cpp').read_text()
        force=source[source.index('bool weather_force_fetch()'):source.index('bool weather_force_pending()')]
        self.assertNotIn('weather_do_fetch',force)
        self.assertIn('weather_paused',force)
        loop=source[source.index('void weather_loop()'):source.index('void weather_set_paused(')]
        self.assertLess(loop.index('if (weather_paused) return;'),loop.index('force_requested.exchange(false)'))
        self.assertNotIn('weather_do_fetch(',loop)
        self.assertLess(loop.index('ble_acquire_network()'),loop.index('xTaskCreate(weather_worker'))

    def test_ota_install_uses_post_tls_heap_floor_after_opening_download_stream(self):
        source = (ROOT / 'src/ota_manager.cpp').read_text()
        install = source[source.index('static bool install_firmware('):source.index('static void record_failure(')]
        run = source[source.index('static void run_ota_update('):source.index('static void ota_worker(')]
        self.assertIn('ota_active_transfer_safety_failure(', install)
        self.assertNotIn('ota_safety_failure(', install)
        self.assertGreaterEqual(run.count('ota_safety_failure('), 2)
