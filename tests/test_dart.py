"""오픈DART 응답을 흉내 내어 필터·변환을 검증한다: python -m unittest tests.test_dart"""
import os
import unittest
from datetime import datetime, timezone
from unittest import mock

from pipeline import dart


class Resp:
    def __init__(self, j):
        self._j = j

    def raise_for_status(self):
        pass

    def json(self):
        return self._j


LIST = {"status": "000", "total_page": 1, "list": [
    {"corp_name": "에스오에스랩", "stock_code": "464080", "report_nm": "단일판매ㆍ공급계약체결", "rcept_no": "20261222000111"},
    {"corp_name": "삼성전자", "stock_code": "005930", "report_nm": "임원ㆍ주요주주특정증권등소유상황보고서", "rcept_no": "20261222000222"},
    {"corp_name": "삼성전자", "stock_code": "005930", "report_nm": "[기재정정]단일판매ㆍ공급계약체결", "rcept_no": "20261222000333"},
    {"corp_name": "비상장", "stock_code": "", "report_nm": "유상증자결정", "rcept_no": "20261222000444"},
]}


class T(unittest.TestCase):
    def test_filter(self):
        with mock.patch.dict(os.environ, {"DART_API_KEY": "k"}), \
             mock.patch("pipeline.dart.requests.get", return_value=Resp(LIST)):
            items = dart.fetch_disclosures(datetime(2026, 12, 22, 3, tzinfo=timezone.utc), pages=1)
        # 코스피·코스닥 두 번 조회되므로 같은 항목이 두 번 → id로 중복 제거는 run.py에서
        self.assertEqual({i.title for i in items}, {"에스오에스랩 단일판매ㆍ공급계약체결"})
        self.assertEqual(items[0].tickers, ["464080"])
        self.assertEqual(items[0].kind, "kr_filing")
        self.assertIn("rcpNo=20261222000111", items[0].url)

    def test_no_key(self):
        with mock.patch.dict(os.environ, {"DART_API_KEY": ""}):
            self.assertEqual(dart.fetch_disclosures(), [])


if __name__ == "__main__":
    unittest.main()
