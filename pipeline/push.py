"""FCM HTTP v1 토픽 푸시. 서버·DB 없이 '종목별 토픽'으로 내 종목 알림을 보낸다.

앱은 사용자가 등록한 종목마다 토픽 t_<티커>를 구독하고,
전체 중요 속보는 토픽 market_high를 구독한다.
Pro 전용 즉시 알림은 앱 쪽에서 무료 사용자의 종목 토픽 구독을 막는 방식으로 구분한다.
"""
from __future__ import annotations

import json
import os
import re

import requests
from google.auth.transport.requests import Request
from google.oauth2 import service_account

_SCOPES = ["https://www.googleapis.com/auth/firebase.messaging"]


def topic_for_ticker(ticker: str) -> str:
    return "t_" + re.sub(r"[^A-Za-z0-9\-_.~]", "_", ticker.upper())


class Pusher:
    def __init__(self) -> None:
        raw = os.environ.get("FCM_SERVICE_ACCOUNT_JSON")
        self.enabled = bool(raw)
        if not self.enabled:
            print("[info] FCM_SERVICE_ACCOUNT_JSON 없음: 푸시 생략")
            return
        info = json.loads(raw)
        self.project = info["project_id"]
        self.creds = service_account.Credentials.from_service_account_info(info, scopes=_SCOPES)

    def send(self, topic: str, title: str, body: str, data: dict[str, str]) -> None:
        if not self.enabled:
            return
        if not self.creds.valid:
            self.creds.refresh(Request())
        msg = {"message": {"topic": topic,
                           "notification": {"title": title, "body": body[:180]},
                           "data": data,
                           "android": {"priority": "high"}}}
        r = requests.post(
            f"https://fcm.googleapis.com/v1/projects/{self.project}/messages:send",
            headers={"Authorization": f"Bearer {self.creds.token}"}, json=msg, timeout=15)
        if r.status_code >= 300:
            print(f"[warn] fcm {topic}: {r.status_code} {r.text[:200]}")


def notify(items: list[dict], pusher: Pusher | None = None, max_per_run: int = 30) -> int:
    """새 기사 중 알림 대상만 보낸다. 반환: 보낸 건수."""
    pusher = pusher or Pusher()
    sent = 0
    for it in items:
        if sent >= max_per_run:
            break
        data = {"id": it["id"], "url": it["url"]}
        if it["importance"] >= 3:
            pusher.send("market_high", it["title_ko"], it["summary_ko"], data)
            sent += 1
        for t in it["tickers"][:3]:
            pusher.send(topic_for_ticker(t), f"[{t}] {it['title_ko']}", it["summary_ko"], data)
            sent += 1
    return sent
