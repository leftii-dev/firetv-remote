import unittest

from firetv_remote.adb import text_arg
from firetv_remote.apps import friendly_name, parse_activities
from firetv_remote.links import am_command, detect

CASES = [
    ("https://www.netflix.com/title/80057281", "netflix", "https://www.netflix.com/title/80057281"),
    ("https://www.netflix.com/watch/80057281?trackId=1", "netflix", "https://www.netflix.com/watch/80057281"),
    ("https://www.netflix.com/browse?jbv=80057281", "netflix", "https://www.netflix.com/title/80057281"),
    ("netflix.com/gb/title/80057281", "netflix", "https://www.netflix.com/title/80057281"),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s", "youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s"),
    ("https://youtu.be/dQw4w9WgXcQ", "youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
    ("https://www.youtube.com/shorts/abcdefghijk", "youtube", "https://www.youtube.com/watch?v=abcdefghijk"),
    ("https://www.primevideo.com/detail/0KRGHGZCHKS920ZQGY5LBRF7MA/", "prime", "https://watch.amazon.com/detail?gti=0KRGHGZCHKS920ZQGY5LBRF7MA"),
    ("https://www.amazon.com/gp/video/detail/B08WJMBJ1C/ref=x", "prime", "https://watch.amazon.com/detail?asin=B08WJMBJ1C"),
    ("https://www.hulu.com/series/abbott-elementary-2a1b", "hulu", "https://www.hulu.com/series/abbott-elementary-2a1b"),
    ("https://www.disneyplus.com/browse/entity-123", "disney", "https://www.disneyplus.com/browse/entity-123"),
    ("https://www.max.com/shows/the-last-of-us/abc", "max", "https://play.max.com/shows/the-last-of-us/abc"),
    ("https://www.paramountplus.com/shows/star-trek/", "paramount", "https://www.paramountplus.com/shows/star-trek/"),
    ("https://tubitv.com/movies/123/foo", "tubi", "https://tubitv.com/movies/123/foo"),
]


class Links(unittest.TestCase):
    def test_detect(self):
        for raw, svc, url in CASES:
            with self.subTest(raw=raw):
                t = detect(raw)
                self.assertIsNotNone(t)
                self.assertEqual(t.service.key, svc)
                self.assertEqual(t.url, url)

    def test_unsupported(self):
        self.assertIsNone(detect("https://example.com/x"))
        self.assertIsNone(detect(""))

    def test_am_quoting(self):
        t = detect("https://www.youtube.com/watch?v=abc'def;rm")
        cmd = am_command(t, "com.amazon.firetv.youtube")
        self.assertIn("-d 'https://www.youtube.com/watch?v=abc%27def%3Brm'", cmd)

    def test_netflix_cmd(self):
        cmd = am_command(detect("https://www.netflix.com/watch/80057281"), "com.netflix.ninja")
        self.assertEqual(cmd, "am start -a android.intent.action.VIEW -n com.netflix.ninja/.MainActivity "
                              "-d 'https://www.netflix.com/watch/80057281' -e source '30'")


class Misc(unittest.TestCase):
    def test_text_arg(self):
        self.assertEqual(text_arg("hi there"), "'hi%sthere'")
        self.assertEqual(text_arg("it's"), "'it'\\''s'")

    def test_names(self):
        self.assertEqual(friendly_name("com.netflix.ninja"), "Netflix")
        self.assertEqual(friendly_name("com.example.superApp"), "Super App")

    def test_parse(self):
        out = "2 activities found:\n  Activity #0:\n    priority=0 x\n    a.b/.Main\n  Activity #1:\n    c.d/c.d.X\n"
        self.assertEqual(parse_activities(out), ["a.b/.Main", "c.d/c.d.X"])


if __name__ == "__main__":
    unittest.main()
