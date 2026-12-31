"""A pretend web, clock, and mailbox."""

import datetime as dt

from sitealarm.fetch import Response, Unreachable

UTC = dt.timezone.utc


class Clock:
    """Time moves only when the code sleeps or a test moves it. Times are given in this
    computer's own time zone, whatever that is."""

    def __init__(self, *local):
        self.set(*local)
        self.slept = 0.0

    def now(self):
        return self.time

    def monotonic(self):
        return self.time.timestamp()

    def sleep(self, seconds):
        assert seconds >= 0
        self.slept += seconds
        self.time += dt.timedelta(seconds=seconds)

    def set(self, *local):
        self.time = dt.datetime(*local).astimezone(UTC)


class Web:
    """Pages by address. A value is bytes (a 200), a status code, a Response, or 'timeout'.
    An unlisted robots.txt is a 404; any other unlisted address fails the test."""

    def __init__(self, clock, pages=None):
        self.clock = clock
        self.pages = dict(pages or {})
        self.log = []                     # (time, address)

    def get(self, url):
        self.log.append((self.clock.monotonic(), url))
        if url in self.pages:
            answer = self.pages[url]
        elif url.endswith("/robots.txt"):
            answer = 404
        else:
            raise AssertionError(f"unexpected request: {url}")
        if answer == "timeout":
            raise Unreachable("TimeoutError: timed out")
        if isinstance(answer, int):
            return Response(answer, {}, b"")
        if isinstance(answer, bytes):
            return Response(200, {}, answer)
        return Response(answer.status, dict(answer.headers), answer.body)

    @property
    def urls(self):
        return [url for _, url in self.log]

    def forget(self):
        self.log.clear()


class RobotsStore:
    def __init__(self):
        self.saved = {}

    def robots(self, host, day):
        return self.saved.get((host, day))

    def save_robots(self, host, day, text):
        self.saved[(host, day)] = text


class Mailbox:
    def __init__(self):
        self.messages = []                # (subject, body)
        self.settings = []
        self.broken = False

    def deliver(self, message, settings):
        from sitealarm.mail import MailError
        if self.broken:
            raise MailError("the mailbox didn't answer")
        self.settings.append(settings)
        self.messages.append((str(message["Subject"]), message.get_content()))

    @property
    def last(self):
        return self.messages[-1]
