"""Exercise the proxy lifecycle and range forwarding with real loopback sockets."""
import socket
from contextlib import ExitStack, closing, contextmanager
from http.client import HTTPConnection, HTTPResponse, IncompleteRead
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import TCPServer, ThreadingMixIn
from struct import pack
import sys
from threading import Event, Thread
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from test_cast_playback import load_module


def production_proxy(http_error=None):
    prefix = 'proxy_test.kodion'
    compat = ModuleType(prefix + '.compatibility')
    vars(compat).update(
        BaseHTTPRequestHandler=BaseHTTPRequestHandler,
        TCPServer=TCPServer,
        ThreadingMixIn=ThreadingMixIn,
        parse_qs=parse_qs,
        urlencode=urlencode,
        urlunsplit=urlunsplit,
        xbmc=SimpleNamespace(Monitor=object, getGlobalIdleTime=lambda: 0),
        xbmcvfs=SimpleNamespace(translatePath=lambda path: path),
    )
    constants = ModuleType(prefix + '.constants')
    vars(constants)['PATHS'] = load_module('kodion/constants/const_paths.py',
                                         prefix + '.constants.const_paths', {})
    redact = ModuleType(prefix + '.utils.redact')

    def parse_test_uri(uri):
        parts = urlsplit(uri)
        return parts, parse_qs(parts.query), uri, {}, uri

    vars(redact)['parse_and_redact_uri'] = parse_test_uri
    # The test jobs do not install the add-on's HTTP client dependencies.
    urllib3 = ModuleType('urllib3')
    exceptions = ModuleType('urllib3.exceptions')
    vars(exceptions)['HTTPError'] = http_error or type('HTTPError', (Exception,), {})
    dependencies = {module.__name__: module for module in
                    (compat, constants, redact, urllib3, exceptions)}
    server = load_module('kodion/network/http_server.py',
                         prefix + '.network.http_server', dependencies)
    vars(dependencies[prefix + '.network'])['get_http_server'] = server.get_http_server
    monitor = load_module('kodion/monitors/service_monitor.py',
                          prefix + '.monitors.service_monitor', dependencies)
    return server, monitor.ServiceMonitor


class LegacyRawResponse:
    """Use stdlib sockets behind the urllib3 read API in dependency-free CI."""

    def __init__(self, response):
        self.response = response

    def read(self, amt, decode_content, cache_content):
        assert not decode_content and not cache_content
        return self.response.read(amt)


class RawResponse(LegacyRawResponse):
    def read1(self, amt, decode_content):
        assert not decode_content
        return self.response.read1(amt)


class HTTPServerRangeTests(unittest.TestCase):
    http_error = None
    timeout = 2
    first = bytes(range(256)) * 128
    rest = b'last upstream bytes' * 4096

    def setUp(self):
        self.proxy, _ = production_proxy(self.http_error)
        self.proxy.RequestHandler.log.debugging = False
        self.prefix_sent = Event()
        self.release_rest = Event()
        self.closed = Event()
        self.calls = []
        self.upstream_range = None
        self.transfer_error = None

    def serve(self, server):
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01},
                        daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, self.timeout)
        self.addCleanup(server.shutdown)

    @contextmanager
    def open_upstream(self, method, path, headers, timeout, legacy):
        raw_type = LegacyRawResponse if legacy else RawResponse
        port = self.upstream.server_address[1]
        with closing(HTTPConnection('127.0.0.1', port, timeout=timeout)) as client:
            client.request(method, path, headers=dict(headers))
            with client.getresponse() as response:
                yield SimpleNamespace(status_code=response.status, reason=response.reason,
                                      is_redirect=False, headers=dict(response.getheaders()),
                                      raw=raw_type(response))

    def start_range(self, *, first=None, legacy=False, truncate=False,
                    upstream_timeout=4, mime='video/mp4'):
        first = self.first if first is None else first
        length = len(first) + len(self.rest)
        content_range = 'bytes 10-{}/{}'.format(length + 9, length + 40)
        byte_range = 'bytes=10-{}'.format(length + 9)
        fixture = self

        class Upstream(BaseHTTPRequestHandler):
            def do_GET(self):
                fixture.upstream_range = self.headers.get('Range')
                self.send_response(206)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Range', content_range)
                self.send_header('Content-Length', str(length))
                self.send_header('Connection', 'close')
                self.end_headers()
                self.wfile.write(first)
                fixture.prefix_sent.set()
                if fixture.release_rest.wait(5) and not truncate:
                    try:
                        self.wfile.write(fixture.rest)
                    except (BrokenPipeError, ConnectionResetError):
                        pass

            def log_message(self, format, *args):
                pass

        self.upstream = HTTPServer(('127.0.0.1', 0), Upstream)
        self.serve(self.upstream)
        context = Mock()
        context.get_settings().httpd_whitelist.return_value = ()
        context.get_settings().httpd_stream_redirect.return_value = False
        proxy = self.proxy.get_http_server('127.0.0.1', 0, context)
        proxy.RequestHandlerClass.requests = SimpleNamespace(
            request=self.forward_upstream(legacy, upstream_timeout))
        self.serve(proxy)
        self.addCleanup(self.release_rest.set)
        sock = socket.create_connection(proxy.server_address, timeout=self.timeout)
        self.addCleanup(sock.close)
        route = (self.proxy.PATHS.STREAM_PROXY + '?__host=cdn.test&__host=backup.test&'
                 + urlencode({'__method': 'GET', 'mime': mime}))
        sock.sendall(('GET {} HTTP/1.1\r\nHost: localhost\r\nRange: {}\r\n\r\n'
                      .format(route, byte_range)).encode('ascii'))
        response = HTTPResponse(sock)
        self.addCleanup(response.close)
        response.begin()
        self.assertEqual(response.status, 206)
        self.assertEqual(response.getheader('Content-Range'), content_range)
        self.assertEqual(response.getheader('Content-Length'), str(length))
        self.assertEqual(response.getheader('Content-Type'), mime)
        self.assertTrue(self.prefix_sent.wait(self.timeout))
        self.assertEqual(self.upstream_range, byte_range)
        return response, sock

    def forward_upstream(self, legacy, timeout):
        fixture = self

        class TrackedResponse:
            def __init__(self, path, method, headers):
                self.stack = ExitStack()
                self.response = self.stack.enter_context(
                    fixture.open_upstream(method, path, headers, timeout, legacy))

            def __getattr__(self, name):
                return getattr(self.response, name)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                try:
                    return self.stack.__exit__(*exc)
                finally:
                    fixture.transfer_error = exc[1]
                    fixture.closed.set()

        def request(url, *, method, headers, allow_redirects, stream, cache):
            assert stream and not allow_redirects and not cache
            parts = urlsplit(url)
            self.calls.append(parts.hostname)
            path = urlunsplit(('', '', parts.path, parts.query, ''))
            return TrackedResponse(path, method, headers)

        return request

    def assert_forwarded_before_release(self, response, first):
        try:
            self.assertEqual(response.read(1), first[:1])
            self.assertEqual(response.read(len(first) - 1), first[1:])
        except TimeoutError:
            self.fail('Proxy withheld the upstream prefix until more body bytes arrived')
        self.assertFalse(self.release_rest.is_set())

    def assert_complete_range(self, *, first, **kwargs):
        response, sock = self.start_range(first=first, **kwargs)
        self.assert_forwarded_before_release(response, first)
        self.release_rest.set()
        self.assertEqual(response.read(), self.rest)
        self.assertEqual(sock.recv(1), b'')
        self.assertTrue(self.closed.wait(self.timeout))
        self.assertEqual(self.calls, ['cdn.test'])

    def test_range_delivers_prefix_before_upstream_releases_rest(self):
        self.assert_complete_range(first=self.first)

    def test_range_delivers_small_partial_read_with_read1(self):
        self.assert_complete_range(first=self.first[:4096], mime='audio/mp4')

    def test_legacy_range_does_not_wait_for_megabyte(self):
        self.assert_complete_range(first=self.first, legacy=True)

    def assert_partial_range_ends_at_eof(self, response, sock):
        with self.assertRaises(IncompleteRead) as truncated:
            response.read()
        self.assertEqual(truncated.exception.partial, b'')
        self.assertEqual(sock.recv(1), b'')
        self.assertTrue(self.closed.wait(self.timeout))
        self.assertEqual(self.calls, ['cdn.test'])

    def test_upstream_timeout_after_prefix_closes_without_retry(self):
        response, sock = self.start_range(upstream_timeout=0.5)
        self.assert_forwarded_before_release(response, self.first)
        self.assert_partial_range_ends_at_eof(response, sock)

    def test_truncated_upstream_body_ends_without_retry(self):
        response, sock = self.start_range(truncate=True)
        self.assert_forwarded_before_release(response, self.first)
        self.release_rest.set()
        self.assert_partial_range_ends_at_eof(response, sock)

    def test_client_abort_after_prefix_closes_upstream_without_retry(self):
        response, sock = self.start_range()
        self.assert_forwarded_before_release(response, self.first)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                        pack('HH' if sys.platform == 'win32' else 'ii', 1, 0))
        response.close()
        sock.close()
        self.release_rest.set()
        self.assertTrue(self.closed.wait(self.timeout))
        self.assertEqual(self.calls, ['cdn.test'])
        self.assertIsInstance(self.transfer_error, ConnectionError)


class HTTPServerShutdownTests(unittest.TestCase):
    def setUp(self):
        self.proxy, self.monitor_class = production_proxy()
        self.context = Mock()
        self.context.get_settings().httpd_whitelist.return_value = ()

    def test_idle_close_releases_listener_and_allows_exclusive_rebind(self):
        server = self.proxy.get_http_server('127.0.0.1', 0, self.context)
        self.addCleanup(TCPServer.server_close, server)
        address = server.server_address
        self.assertGreaterEqual(server.fileno(), 0)

        server.server_close()
        self.assertEqual(server.fileno(), -1)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as rebound:
            rebound.bind(address)
            rebound.listen()
            rebound.settimeout(2)
            server.server_close()
            self.assertEqual(server.fileno(), -1)
            with socket.create_connection(address, timeout=2):
                accepted, _ = rebound.accept()
                accepted.close()

    def test_restart_closes_active_handler_and_serves_ping_on_same_port(self):
        # Skip Kodi settings setup, but run the production service lifecycle.
        with patch.object(self.monitor_class, 'onSettingsChanged'):
            monitor = self.monitor_class(self.context)
        monitor._httpd_address = monitor._old_httpd_address = '127.0.0.1'
        monitor._httpd_port = monitor._old_httpd_port = 0

        self.assertTrue(monitor.start_httpd())
        original = monitor.httpd
        original_thread = monitor.httpd_thread
        self.addCleanup(TCPServer.server_close, original)
        self.addCleanup(self.stop_proxy, monitor)
        monitor._httpd_port = original.server_address[1]
        client = HTTPConnection(*original.server_address, timeout=2)
        self.addCleanup(client.close)
        client.request('GET', '/youtube/client_ip')
        response = client.getresponse()
        self.assertEqual(response.status, 200)
        response.read()  # The HTTP/1.1 handler remains active on keep-alive.
        handler, = original._handlers
        self.assertFalse(handler.rfile.closed)

        self.assertTrue(monitor.restart_httpd())

        self.assertTrue(handler.rfile.closed)
        self.assertTrue(handler.wfile.closed)
        self.assertEqual(handler.request.fileno(), -1)
        self.assertEqual(client.sock.recv(1), b'')
        self.assertFalse(original_thread.is_alive())
        self.assertEqual(original.fileno(), -1)
        self.assertEqual(monitor.httpd.server_address, original.server_address)

        restarted = HTTPConnection(*monitor.httpd.server_address, timeout=2)
        self.addCleanup(restarted.close)
        restarted.request('GET', '/youtube/ping')
        self.assertEqual(restarted.getresponse().status, 204)

    @staticmethod
    def stop_proxy(monitor):
        server = monitor.httpd
        if server is not None:
            try:
                monitor.shutdown_httpd(terminate=True)
            finally:
                TCPServer.server_close(server)  # Also clean up on the leaking base.
