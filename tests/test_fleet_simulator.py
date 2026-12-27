import io
import json
import os
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from fleet import simulator as sim


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        self.clock = sim.new_clock(0)
        self.offer = dict(target_id='target', manifest_url='https://example.com/v1.json',
                          version='1.0.0', channel='stable', sha256='a' * 64)

    def test_denied_expired_and_changed_authorization_never_install(self):
        for response in ({'authorized': False},
                         {'authorized': True, 'expires_at': 0, 'update_offer': self.offer},
                         {'authorized': True, 'expires_at': 9999999999,
                          'update_offer': {**self.offer, 'sha256': 'b' * 64}}):
            with self.subTest(response=response), mock.patch.object(sim, 'api', return_value=response):
                self.assertFalse(sim.process_offer('http://local', self.clock, self.offer, True))
                self.assertEqual(self.clock['firmware_version'], '0.2.2')

    def test_pause_http_denial_never_installs(self):
        with mock.patch.object(sim, 'api', side_effect=HTTPError('url', 409, 'paused', {}, None)):
            with self.assertRaises(HTTPError):
                sim.process_offer('http://local', self.clock, self.offer, True)
        self.assertEqual(self.clock['firmware_version'], '0.2.2')

    def test_fake_update_is_explicit_and_retries_lost_ack(self):
        authorized = {'authorized': True, 'expires_at': 9999999999, 'update_offer': self.offer}
        with mock.patch.object(sim, 'api', side_effect=[authorized, OSError('offline')]):
            with self.assertRaises(OSError):
                sim.process_offer('http://local', self.clock, self.offer, True)
        self.assertEqual(self.clock['firmware_version'], '1.0.0')
        self.assertIn('pending_update', self.clock)
        with mock.patch.object(sim, 'api', return_value={}) as call:
            sim.report_pending('http://local', self.clock)
            self.assertEqual(call.call_args.args[3]['status'], 'boot_validated')
        self.assertNotIn('pending_update', self.clock)

    def test_default_simulator_defers_and_legacy_command_cannot_install(self):
        with mock.patch.object(sim, 'api', return_value={}) as call:
            self.assertFalse(sim.process_offer('http://local', self.clock, self.offer))
            self.assertTrue(call.call_args.args[1].endswith('/result'))
        status, reason = sim.process_command(self.clock, dict(id='old', type='ota_install', payload=self.offer))
        self.assertEqual((status, reason), ('failed', 'requires_rollout_target'))
        self.assertEqual(self.clock['firmware_version'], '0.2.2')

    def test_server_interval_and_feature_capability_payload(self):
        with mock.patch.object(sim, 'api', return_value={'commands': [], 'next_checkin_seconds': 320}) as call, \
             mock.patch.object(sim.time, 'time', return_value=1000), mock.patch.object(sim.random, 'randint', return_value=0):
            sim.check_in('http://local', self.clock, features=True)
            self.assertEqual(self.clock['next_checkin_at'], 1320)
            self.assertEqual(call.call_args.args[3]['capabilities'], ['fleet_rollout_v1'])
            self.assertEqual(call.call_args.args[3]['features']['data_source'], 'demo')

    def test_auth_loss_preserves_identity_for_reregistration(self):
        self.clock['registered'] = True
        installation = self.clock['installation_id']
        with mock.patch.object(sim, 'api', side_effect=HTTPError('url', 401, 'deleted', {}, None)):
            with self.assertRaises(HTTPError):
                sim.visit('http://local', self.clock)
        self.assertFalse(self.clock['registered'])
        self.assertEqual(self.clock['installation_id'], installation)

    def test_state_is_private_and_reduced_count_preserves_identities(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, 'clocks.json')
            sim.save_state(path, [self.clock, sim.new_clock(1)])
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(len(sim.load_state(path, 1)), 2)

    def test_each_visit_checkpoints_partial_results_for_restart(self):
        command = dict(id='patch', type='config_patch', payload={})
        authorized = {'authorized': True, 'expires_at': 9999999999, 'update_offer': self.offer}
        clocks = [self.clock, sim.new_clock(1), sim.new_clock(2)]
        clocks[2]['extra'] = ['quoted "text"', '☃', {'nested': True}]
        snapshots = []
        replace = os.replace

        def capture(source, destination):
            self.assertEqual(os.stat(source).st_mode & 0o777, 0o600)
            replace(source, destination)
            snapshots.append(sim.load_state(destination, 0))

        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, 'clocks.json')
            with open(path, 'w') as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump({'clocks': clocks}, stream, indent=2)
            argv = ['simulator', '--once', '--count', '2', '--state', path, '--simulate-updates']
            responses = [
                {}, {'commands': [command]}, OSError('lost command result'),
                {}, {'commands': [], 'update_offer': self.offer}, authorized, OSError('lost update result'),
            ]
            with mock.patch('sys.argv', argv), mock.patch.object(sim, 'api', side_effect=responses), \
                 mock.patch.object(sim, 'encode_clock', wraps=sim.encode_clock) as encode, \
                 mock.patch.object(os, 'replace', side_effect=capture):
                sim.main()

            self.assertEqual(encode.call_count, len(clocks) + 2)
            initial, first, second = snapshots
            self.assertEqual(initial, clocks)
            self.assertEqual(first[1:], clocks[1:])
            self.assertEqual(first[0]['completed_commands'], ['patch'])
            self.assertEqual(first[0]['failures'], 1)
            self.assertEqual(second[0], first[0])
            self.assertEqual(second[1]['pending_update'], {'target_id': 'target', 'version': '1.0.0'})
            self.assertEqual(second[1]['failures'], 1)
            self.assertEqual(second[2], clocks[2])

            retry = [{'commands': [command]}, {}, {}, {'commands': []}]
            with mock.patch('sys.argv', argv), mock.patch.object(sim, 'api', side_effect=retry) as api:
                sim.main()
            self.assertEqual(api.call_args_list[2].args[1], '/device/v1/updates/target/result')
            recovered = sim.load_state(path, 0)
            self.assertEqual(recovered[0]['config_revision'], 'sim-2')
            self.assertNotIn('pending_update', recovered[1])
            self.assertEqual([c['failures'] for c in recovered[:2]], [0, 0])
            self.assertEqual(recovered[2], clocks[2])

    def test_skipped_clock_keeps_its_slot_when_next_visit_is_interrupted(self):
        self.clock['next_checkin_at'] = 9999999999
        other = sim.new_clock(1)
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, 'clocks.json')
            sim.save_state(path, [self.clock, other])
            with mock.patch('sys.argv', ['simulator', '--count', '2', '--state', path]), \
                 mock.patch.object(sim, 'api', side_effect=[{}, KeyboardInterrupt()]), \
                 self.assertRaises(KeyboardInterrupt):
                sim.main()
            self.assertEqual(sim.load_state(path, 0), [self.clock, {**other, 'registered': True}])


class LocalWorkerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = os.path.join(temp.name, 'state.json')
        self.clocks = [dict(sim.new_clock(i), registered=True) for i in range(4)]
        self.argv = ['simulator', '--state', self.path, '--count', '3', '--once']

    def run_once(self, *options):
        sim.save_state(self.path, self.clocks)
        with mock.patch('sys.argv', self.argv + list(options)):
            sim.main()
        return sim.load_state(self.path, 0)

    def test_only_unique_registered_loopback_clocks_use_workers(self):
        for server in ('http://127.0.0.1:8080', 'https://[::1]/'):
            self.assertTrue(sim.parallel_safe(server, self.clocks))
        for server in ('https://fleet.invalid', 'http://127.0.0.1@fleet.invalid',
                       'http://127.0.0.1.invalid', 'http://localhost', 'http://[::1]/proxy'):
            self.assertFalse(sim.parallel_safe(server, self.clocks))
        first = self.clocks[0]
        with mock.patch.object(sim, 'ThreadPoolExecutor', side_effect=AssertionError), \
             mock.patch.object(sim, 'api', return_value={'commands': []}) as api:
            self.run_once()
            self.run_once('--workers', '2', '--server', 'https://fleet.invalid')
            for change in ({'installation_id': first['installation_id'].upper()},
                           {'credential': first['credential']}, {'registered': False}):
                with mock.patch.dict(self.clocks[1], change):
                    self.run_once('--workers', '2')
            self.assertEqual([c.args[1] for c in api.call_args_list[-4:]],
                             ['/device/v1/check-in', '/device/v1/register',
                              '/device/v1/check-in', '/device/v1/check-in'])

    def test_worker_bounds_before_state_creation(self):
        for count in ('0', '17'):
            with mock.patch('sys.argv', self.argv + ['--workers', count]), \
                 mock.patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
                sim.main()
            self.assertFalse(os.path.exists(self.path))

    def test_partial_failure_checkpoints_do_not_include_in_flight_changes(self):
        first, second, third, unselected = self.clocks
        patch_started = threading.Event()
        auth_saved = threading.Event()
        snapshots = []
        write = sim.write_snapshot

        def capture(path, records):
            write(path, records)
            saved = sim.load_state(path, 0)
            snapshots.append(saved)
            if not saved[1]['registered']:
                auth_saved.set()

        def fake(url, path, credential, payload):
            if credential == first['credential']:
                if path.endswith('/check-in'):
                    return {'commands': [dict(id='patch', type='config_patch', payload={})]}
                patch_started.set()
                self.assertTrue(auth_saved.wait(3))
                raise OSError(credential)
            if credential == second['credential']:
                self.assertTrue(patch_started.wait(3))
                raise HTTPError(url, 401, credential, {}, None)
            self.assertEqual(credential, third['credential'])
            return {'commands': [dict(id='channel', type='set_channel', payload={'channel': 'preview'})]}

        with mock.patch.object(sim, 'api', fake), mock.patch.object(sim, 'write_snapshot', capture), \
             mock.patch('sys.stdout', io.StringIO()) as output:
            saved = self.run_once('--workers', '2')
        # Fixture, initial save, then one checkpoint per visit in completion order.
        self.assertEqual(len(snapshots), 5)
        self.assertEqual(snapshots[2][0], first)
        self.assertFalse(snapshots[2][1]['registered'])
        self.assertEqual(snapshots[3][0]['completed_commands'], ['patch'])
        self.assertEqual([c['failures'] for c in saved[:3]], [1, 1, 0])
        self.assertEqual(saved[2]['channel'], 'preview')
        self.assertEqual(saved[3], unselected)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertIn('checked in 1 clocks; processed 1 commands', output.getvalue())
        for clock in self.clocks:
            self.assertNotIn(clock['credential'], output.getvalue())

    def test_interrupt_drains_only_current_batch_and_persists_partial_command(self):
        barrier = threading.Barrier(2, timeout=3)

        def fake(url, path, credential, payload):
            if path.endswith('/check-in'):
                barrier.wait()
                if credential == self.clocks[0]['credential']:
                    return {'commands': [dict(id='patch', type='config_patch', payload={})]}
                return {'commands': []}
            raise KeyboardInterrupt

        with mock.patch.object(sim, 'api', fake), self.assertRaises(KeyboardInterrupt):
            self.run_once('--workers', '2')
        saved = sim.load_state(self.path, 0)
        self.assertEqual(saved[0]['completed_commands'], ['patch'])
        self.assertEqual(saved[1]['failures'], 0)
        self.assertEqual(saved[2:], self.clocks[2:])

    def test_workers_bypass_proxies_and_reject_redirects(self):
        def redirect(handler, request):
            self.assertEqual(request.host, '127.0.0.1:8080')
            response = mock.Mock(code=302, msg='Found', info=lambda: {'location': 'https://fleet.invalid'})
            return response

        with mock.patch.object(sim.urllib.request.HTTPHandler, 'http_open', redirect), \
             mock.patch.object(sim.urllib.request.HTTPSHandler, 'https_open', side_effect=AssertionError), \
             mock.patch.object(sim.urllib.request, 'getproxies', side_effect=AssertionError), \
             mock.patch.object(sim.urllib.request, 'urlopen', side_effect=AssertionError), \
             mock.patch('sys.stdout', io.StringIO()) as output:
            saved = self.run_once('--workers', '2')
        self.assertEqual(output.getvalue().count('HTTP 302'), 3)
        self.assertEqual([c['failures'] for c in saved[:3]], [1, 1, 1])

    def test_continuous_pass_skips_future_clock_and_keeps_state_slots(self):
        self.argv.remove('--once')
        self.clocks[1]['next_checkin_at'] = 9999999999
        with mock.patch.object(sim, 'api', return_value={'commands': []}) as api, \
             mock.patch.object(sim.time, 'sleep', side_effect=KeyboardInterrupt), \
             self.assertRaises(KeyboardInterrupt):
            self.run_once('--workers', '2')
        self.assertCountEqual([c.args[2] for c in api.call_args_list],
                              [self.clocks[i]['credential'] for i in (0, 2)])
        saved = sim.load_state(self.path, 0)
        self.assertEqual(saved[1::2], self.clocks[1::2])
        self.assertTrue(all('next_checkin_at' in c for c in saved[::2]))
