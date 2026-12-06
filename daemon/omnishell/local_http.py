"""HTTP to a service on this machine (whisper-server, llama-server): never through a proxy.

urllib.request.urlopen follows http_proxy from the environment. With a proxy set and no no_proxy for the loopback,
dictated audio would leave the machine; an opener with an empty ProxyHandler connects directly, whatever the environment.
"""
import urllib.request

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def urlopen(url, data=None, timeout=None):
    """urllib.request.urlopen for a local URL (a string or a Request), without proxy."""
    return _OPENER.open(url, data, timeout) if timeout is not None else _OPENER.open(url, data)
