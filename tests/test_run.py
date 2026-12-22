"""네트워크·API 키 없이 파이프라인 흐름을 검증한다: python -m unittest tests.test_run"""
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from pipeline.sources import Source, parse_feed

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Acme Corp Reports Record Q3 Revenue (NASDAQ: ACME)</title>
<link>https://example.com/a</link><description>&lt;p&gt;Revenue rose 20%.&lt;/p&gt;</description>
<pubDate>%s</pubDate></item></channel></rss>"""


class T(unittest.TestCase):
    def test_end_to_end(self):
        now = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT").encode()
        src = Source("pr", "PR Wire", "x", "press_release", 2, True)
        items = parse_feed(src, RSS.replace(b"%s", now))
        self.assertEqual(items[0].tickers, ["ACME"])
        self.assertEqual(items[0].text, "Revenue rose 20%.")

        with tempfile.TemporaryDirectory() as d:
            os.environ["SITE_DIR"] = d
            import importlib, pipeline.run as run
            importlib.reload(run)
            fake_sum = lambda todo: {r["id"]: {"title_ko": "애크미, 3분기 매출 사상 최대", "summary_ko": "매출 20% 증가.",
                                               "explain_ko": "", "category": "earnings", "importance": 3, "tickers": ["ACME"]} for r in todo}
            sent = []
            res = run.main(fetch=lambda: items, summarizer=fake_sum, notifier=lambda xs: sent.extend(xs) or len(xs), enrich=None, enrich_kr=None, update_stocks=None)
            self.assertEqual(res["new"], 1)
            latest = json.loads((Path(d) / "v1/latest.json").read_text())
            self.assertEqual(latest["items"][0]["title_ko"], "애크미, 3분기 매출 사상 최대")
            self.assertTrue((Path(d) / "v1/tickers/ACME.json").exists())
            self.assertEqual(len(sent), 1)
            # 두 번째 실행: 같은 기사는 다시 처리하지 않음
            self.assertEqual(run.main(fetch=lambda: items, summarizer=fake_sum, notifier=lambda xs: 0, enrich=None, enrich_kr=None, update_stocks=None)["new"], 0)


if __name__ == "__main__":
    unittest.main()
