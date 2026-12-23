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
    ("https://www.primevideo.com/detail/Dog-Man/0IVKG6FMNDM8ABXTP3CTGADD9B/", "prime", "https://www.primevideo.com/detail/0IVKG6FMNDM8ABXTP3CTGADD9B"),
    ("https://www.amazon.com/gp/video/detail/B08WJMBJ1C/ref=x", "prime", "https://www.primevideo.com/detail/B08WJMBJ1C"),
    ("https://www.primevideo.com/detail?gti=amzn1.dv.gti.3eda7519-c1dc-4886-b8e4-43aafe1ade5f", "prime", "https://watch.amazon.com/detail?gti=amzn1.dv.gti.3eda7519-c1dc-4886-b8e4-43aafe1ade5f"),
    ("https://www.disneyplus.com/browse/entity-fa6973b9-e7cf-49fb-81a2-d4908e4bf694", "disney", "https://www.disneyplus.com/browse/entity-fa6973b9-e7cf-49fb-81a2-d4908e4bf694"),
    ("https://www.hulu.com/series/abbott-elementary-2a1b", "hulu", "https://www.hulu.com/series/abbott-elementary-2a1b"),
    ("https://www.disneyplus.com/series/bluey/1xy9TAOQ0M3r", "disney", "https://www.disneyplus.com/series/bluey/1xy9TAOQ0M3r"),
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


class Resolve(unittest.TestCase):
    def test_prime_page(self):
        from firetv_remote.links import prime_title_id
        page = ('"gti":"amzn1.dv.gti.11111111-1111-1111-1111-111111111111" ' * 5 +
                '"pageTitleId":"amzn1.dv.gti.3eda7519-c1dc-4886-b8e4-43aafe1ade5f"')
        self.assertEqual(prime_title_id(page), "amzn1.dv.gti.3eda7519-c1dc-4886-b8e4-43aafe1ade5f")
        self.assertIsNone(prime_title_id("nothing here"))

    def test_needs_lookup(self):
        self.assertEqual(detect("https://www.primevideo.com/detail/0IVKG6FMNDM8ABXTP3CTGADD9B").resolve, "prime")
        self.assertEqual(detect("https://www.disneyplus.com/series/bluey/1xy9TAOQ0M3r").resolve, "disney")
        self.assertEqual(detect("https://www.disneyplus.com/browse/entity-fa6973b9-e7cf-49fb-81a2-d4908e4bf694").resolve, "")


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


class WakeOnLanTests(unittest.TestCase):
    def test_packet(self):
        from firetv_remote.adb import wol_packet
        p = wol_packet("02:00:00:aa:bb:cc")
        self.assertEqual(len(p), 102)
        self.assertEqual(p[:6], b"\xff" * 6)
        self.assertEqual(p[6:12], bytes.fromhex("020000aabbcc"))
        with self.assertRaises(ValueError):
            wol_packet("02:00")

    def test_arp_lookup(self):
        import tempfile
        from firetv_remote.adb import arp_mac
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("IP address       HW type     Flags       HW address            Mask     Device\n"
                    "10.0.0.5         0x1         0x2         02:00:00:AA:BB:CC     *        wlan0\n"
                    "10.0.0.6         0x1         0x0         00:00:00:00:00:00     *        wlan0\n")
        self.assertEqual(arp_mac("10.0.0.5", f.name), "02:00:00:aa:bb:cc")
        self.assertEqual(arp_mac("10.0.0.6", f.name), "")
        self.assertEqual(arp_mac("10.0.0.7", f.name), "")
