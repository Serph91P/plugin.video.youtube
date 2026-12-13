"""SponsorBlock contracts at the HTTP and Kodi playback boundaries."""
import importlib.util
import json
from threading import Event
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from test_cast_playback import ROOT, production_modules


VIDEO = 'synthetic'
SETTING = 'kodion.sponsorblock.enabled'
URL_PATH = '/api/skipSegments/b3cc0?category=sponsor&actionType=skip'


def entry(start, end, **fields):
    return dict(segment=[start, end], category='sponsor', actionType='skip',
                videoDuration=0) | fields


def load_sponsorblock():
    path = ROOT / 'kodion/network/sponsorblock.py'
    spec = importlib.util.spec_from_file_location('test_sponsorblock_production', path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SponsorBlockSettingsTests(unittest.TestCase):
    def test_sponsorblock_is_off_by_default_and_discloses_the_service(self):
        root = ET.parse(ROOT.parents[1] / 'settings.xml')
        setting = root.find(f'.//setting[@id="{SETTING}"]')
        if setting is None:
            self.fail('opt-in setting missing')
        self.assertEqual(setting.get('type'), 'boolean')
        self.assertEqual(setting.findtext('default'), 'false')
        strings = (ROOT.parents[1] / 'language/resource.language.en_gb/strings.po').read_text()
        disclosure = strings.split(f'msgctxt "#{setting.get("help")}"', 1)[1].split('msgstr', 1)[0]
        self.assertIn('sponsor.ajay.app', disclosure)
        self.assertIn('hash', disclosure)


class SponsorBlockLookupTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT / 'kodion/network/sponsorblock.py').is_file(), 'lookup missing')
        self.module = load_sponsorblock()
        connect = patch.object(self.module, 'HTTPSConnection')
        self.connect = connect.start()
        self.addCleanup(connect.stop)
        self.connection = self.connect.return_value
        self.response = self.connection.getresponse.return_value.__enter__.return_value
        self.response.status = 200

    def reply(self, segments):
        self.response.read.return_value = json.dumps([
            {'videoID': 'collision', 'segments': [entry(0, 100)]},
            {'videoID': VIDEO, 'segments': segments},
        ]).encode()

    def test_single_anonymous_prefix_request_selects_exact_id_locally(self):
        self.reply([entry(10, 20)])
        self.assertEqual(self.module.lookup(VIDEO, 100), [(10, 20)])
        self.connect.assert_called_once_with('sponsor.ajay.app', timeout=2)
        self.connection.request.assert_called_once_with('GET', URL_PATH)
        self.connection.close.assert_called_once()

    def test_invalid_stale_and_non_sponsor_intervals_are_ignored(self):
        self.reply([entry(2, 4), entry(3, 5), entry(-1, 10), entry(30, 20),
                    entry(20, float('inf')), entry(float('nan'), 20), entry(4, 101),
                    entry(True, 20), entry('10', 20), entry(1, 9, videoDuration=60),
                    entry(1, 9, videoDuration=float('inf')), entry(1, 9, category='intro'),
                    entry(1, 9, actionType='mute'), {'segment': [1]}, None])
        self.assertEqual(self.module.lookup(VIDEO, 100), [(2, 5)])

    def test_no_match_or_unusable_response_fails_open_without_retry(self):
        for status, body in [(200, b'[{"videoID":"collision","segments":[]}]'),
                             (200, b'no JSON'), (200, b'{}'), (302, b''),
                             (404, b''), (429, b''), (503, b'')]:
            with self.subTest(status=status, body=body):
                self.connection.reset_mock()
                self.response.status = status
                self.response.read.return_value = body
                self.assertEqual(self.module.lookup(VIDEO, 100), [])
                self.connection.request.assert_called_once()
                self.connection.close.assert_called_once()

    def test_timeout_fails_open_without_retry(self):
        self.connection.getresponse.side_effect = TimeoutError
        self.assertEqual(self.module.lookup(VIDEO, 100), [])
        self.connection.request.assert_called_once()
        self.connection.close.assert_called_once()

    def test_results_are_nonblocking_and_a_segment_is_consumed_once(self):
        self.reply([entry(10, 20)])
        started, release = Event(), Event()

        response_bytes = self.response.read.return_value

        def read(_size):
            started.set()
            if not release.wait(5):
                raise TimeoutError
            return response_bytes

        self.response.read.side_effect = read
        session = self.module.SponsorBlock(VIDEO, 100)
        try:
            self.assertTrue(started.wait(5))
            self.assertIsNone(session.skip_target(11, 100))
        finally:
            release.set()
            session._lookup.join(5)
        self.assertIsNone(session.skip_target(11, 80))
        self.assertIsNone(session.skip_target(20, 100))
        self.assertEqual(session.skip_target(10, 100), 20)
        self.assertIsNone(session.skip_target(11, 100))


class SponsorBlockPlaybackTests(unittest.TestCase):
    def run_playback(self, *, enabled=True, eligible=True, live=False,
                     duration=100, transition=None, target=20, previous_seek=False,
                     opt_out=None, late_file_change=False):
        _, module = production_modules()
        provider, context = Mock(), Mock()
        provider.get_client.return_value.logged_in = False
        context.abort_requested.return_value = False
        context.is_plugin_path.return_value = False
        settings = context.get_settings.return_value
        settings.get_bool.side_effect = lambda key, *_: key == SETTING and enabled
        settings.get_play_count_min_percent.return_value = 90
        saved_enabled = enabled

        def fresh_settings():
            return Mock(get_bool=lambda key, **_: key == SETTING and saved_enabled)

        def disable_sponsorblock():
            nonlocal saved_enabled
            # Kodi saves first; the service replaces its cached settings on a delayed callback.
            saved_enabled = False

        player = module.PlayerMonitor(provider, context, Mock())
        player.isPlaying = Mock(return_value=True)
        player.getPlayingFile = Mock(return_value='fixture-url')
        player.getTime = Mock(return_value=11)
        player.getTotalTime = Mock(return_value=duration)
        player.seekTime = Mock()
        if opt_out == 'before-lookup':
            def read_duration():
                disable_sponsorblock()
                return duration
            player.getTotalTime.side_effect = read_duration
        if late_file_change:
            def read_position():
                if player.getTime.call_count == 2:
                    # getTime can already be reading the next video before its callback.
                    player.getPlayingFile.return_value = 'other-file'
                    return 12
                return 11
            player.getTime.side_effect = read_position
        if previous_seek:
            player.total_time = duration
            player.onPlayBackSeek(11000, 3000)
        monitor = Mock()
        data = {'video_id': VIDEO, 'playing_file': 'fixture-url', 'video_status': {'live': live},
                'sponsorblock': eligible}
        with patch.object(module.threading, 'Thread'):
            playback = module.PlayerMonitorThread(player, provider, context, monitor, data)
        player.threads.append(playback)
        lookup = Mock()
        lookup.return_value.skip_target.return_value = target

        def stop_or_switch(_seconds):
            if transition == 'stop':
                player.onPlayBackStopped()
            elif transition == 'same-file':
                player.onPlayBackStarted()
            elif transition == 'other-file':
                player.getPlayingFile.return_value = 'other-file'
            elif transition == 'seek':
                player.onPlayBackSeek(5000, -6000)
            else:
                playback.stop()

        # Model a lookup result becoming available at the same time as a transition.
        if transition:
            def deliver_result(*_):
                stop_or_switch(0)
                return 20
            lookup.return_value.skip_target.side_effect = deliver_result
        monitor.waitForAbort.side_effect = lambda seconds: playback.stop()
        if opt_out == 'pending-lookup':
            lookup.return_value.skip_target.side_effect = [None, 20]

            def wait_for_result(_seconds):
                if monitor.waitForAbort.call_count == 1:
                    disable_sponsorblock()
                else:
                    playback.stop()
            monitor.waitForAbort.side_effect = wait_for_result

        with patch.object(module, 'SponsorBlock', lookup, create=True), \
             patch.object(module, 'XbmcPluginSettings', fresh_settings, create=True):
            playback.run()
        self.assertTrue(playback.ended())
        return player, lookup

    def test_playback_reaches_seek_with_enabled_vod(self):
        player, lookup = self.run_playback()
        lookup.assert_called_once_with(VIDEO, 100)
        player.seekTime.assert_called_once_with(20)

    def test_disabled_live_and_unconfirmed_playback_never_lookup(self):
        for args in [{'enabled': False}, {'live': True}, {'eligible': False}, {'duration': 0}]:
            with self.subTest(args=args):
                player, lookup = self.run_playback(**args)
                lookup.assert_not_called()
                player.seekTime.assert_not_called()

    def test_no_segment_keeps_normal_playback(self):
        player, lookup = self.run_playback(target=None)
        lookup.assert_called_once()
        player.seekTime.assert_not_called()

    def test_seek_without_av_change_does_not_disable_future_skips(self):
        player, lookup = self.run_playback(previous_seek=True)
        lookup.assert_called_once()
        player.seekTime.assert_called_once_with(20)

    def test_stop_seek_and_file_change_discard_ready_result(self):
        for transition in ('stop', 'same-file', 'other-file', 'seek'):
            with self.subTest(transition=transition):
                player, lookup = self.run_playback(transition=transition)
                lookup.assert_called_once()
                player.seekTime.assert_not_called()

    def test_saved_opt_out_before_lookup_prevents_request(self):
        player, lookup = self.run_playback(opt_out='before-lookup')
        lookup.assert_not_called()
        player.seekTime.assert_not_called()

    def test_saved_opt_out_while_lookup_pending_prevents_seek(self):
        player, lookup = self.run_playback(opt_out='pending-lookup')
        lookup.assert_called_once_with(VIDEO, 100)
        player.seekTime.assert_not_called()

    def test_file_switch_during_final_time_read_prevents_seek(self):
        player, lookup = self.run_playback(late_file_change=True)
        lookup.assert_called_once_with(VIDEO, 100)
        self.assertEqual(player.getPlayingFile(), 'other-file')
        player.seekTime.assert_not_called()
