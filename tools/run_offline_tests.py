"""Run regression tests with fake credentials and external networking disabled."""
import logging
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def main():
    sys.path.insert(0, str(ROOT))
    sys.dont_write_bytecode = True
    logging.disable(logging.CRITICAL)
    os.environ.update(TELEGRAM_TOKEN='123456789:OFFLINE_TEST_TOKEN',
                      WEBTOP_USERNAME='offline-user', WEBTOP_PASSWORD='offline-password',
                      WEBTOP_BASE_URL='https://school.test', ALLOWED_CHAT_IDS='123')
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex
    resolve = socket.getaddrinfo

    def permitted(host):
        return host in ('127.0.0.1', '::1', 'localhost', None,
                        b'127.0.0.1', b'::1', b'localhost')

    def guarded_connect(sock, address):
        if isinstance(address, tuple) and not permitted(address[0]):
            raise OSError('External networking is disabled in the test suite')
        return connect(sock, address)

    def guarded_connect_ex(sock, address):
        if isinstance(address, tuple) and not permitted(address[0]):
            raise OSError('External networking is disabled in the test suite')
        return connect_ex(sock, address)

    def guarded_resolve(host, *args, **kwargs):
        if not permitted(host):
            raise OSError('External DNS is disabled in the test suite')
        return resolve(host, *args, **kwargs)

    with tempfile.TemporaryDirectory(prefix='webtop-offline-tests-') as directory:
        for variable, filename in (('WEBTOP_AUTH_STATE_FILE', 'auth.sqlite'),
                                   ('WEBTOP_LOGIN_RETRY_FILE', 'retry.sqlite'),
                                   ('WEBTOP_SESSION_FILE', 'session.dpapi')):
            os.environ[variable] = str(Path(directory) / filename)
        with patch.object(socket.socket, 'connect', guarded_connect), \
                patch.object(socket.socket, 'connect_ex', guarded_connect_ex), \
                patch.object(socket, 'getaddrinfo', guarded_resolve):
            suite = unittest.defaultTestLoader.discover(str(ROOT))
            result = unittest.TextTestRunner(verbosity=1).run(suite)
        return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
