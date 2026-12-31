"""No test may touch the network. Any attempt to open a connection fails the test."""

import socket


def _blocked(*args, **kwargs):
    raise AssertionError("a test tried to use the network")


socket.socket.connect = _blocked
socket.socket.connect_ex = _blocked
socket.create_connection = _blocked
socket.getaddrinfo = _blocked
