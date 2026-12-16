"""Exercise the proxy shutdown and restart with real loopback sockets."""
import socket
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer, ThreadingMixIn
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from test_cast_playback import load_module


def production_proxy():
    prefix = 'proxy_test.kodion'
    compat = ModuleType(prefix + '.compatibility')
    vars(compat).update(
        BaseHTTPRequestHandler=BaseHTTPRequestHandler,
        TCPServer=TCPServer,
        ThreadingMixIn=ThreadingMixIn,
        xbmc=SimpleNamespace(Monitor=object, getGlobalIdleTime=lambda: 0),
        xbmcvfs=SimpleNamespace(translatePath=lambda path: path),
    )
    constants = ModuleType(prefix + '.constants')
    vars(constants)['PATHS'] = load_module('kodion/constants/const_paths.py',
                                         prefix + '.constants.const_paths', {})
    redact = ModuleType(prefix + '.utils.redact')
    vars(redact)['parse_and_redact_uri'] = lambda uri: (urlsplit(uri), {}, uri, {}, uri)
    # The test jobs do not install the add-on's HTTP client dependencies.
    urllib3 = ModuleType('urllib3')
    exceptions = ModuleType('urllib3.exceptions')
    vars(exceptions)['HTTPError'] = type('HTTPError', (Exception,), {})
    dependencies = {module.__name__: module for module in
                    (compat, constants, redact, urllib3, exceptions)}
    server = load_module('kodion/network/http_server.py',
                         prefix + '.network.http_server', dependencies)
    vars(dependencies[prefix + '.network'])['get_http_server'] = server.get_http_server
    monitor = load_module('kodion/monitors/service_monitor.py',
                          prefix + '.monitors.service_monitor', dependencies)
    return server, monitor.ServiceMonitor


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
