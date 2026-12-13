"""共享 pytest fixture：每个测试独立的 app + client（离线运行，不依赖 Docker）。"""

from __future__ import annotations

import sqlite3

import pytest
from starlette.testclient import TestClient

from driveops.app import create_app
from driveops.config import Config

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "secret12345"


@pytest.fixture()
def cfg(tmp_path) -> Config:
    return Config(data_dir=tmp_path / "data").finalize()


@pytest.fixture()
def app(cfg):
    return create_app(cfg)


@pytest.fixture()
def db_conn(cfg) -> sqlite3.Connection:
    """直接访问数据库，用于断言软删除行与审计记录。"""
    conn = sqlite3.connect(cfg.db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def csrf(client) -> str:
    return client.get("/api/v1/auth/csrf").json()["data"]["token"]


@pytest.fixture()
def authed(client, csrf) -> str:
    """初始化管理员并登录；返回 CSRF token。"""
    response = client.post(
        "/api/v1/auth/setup",
        json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD, "display_name": "管理员"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200, response.text
    return csrf


def make_platform(client, csrf_token: str, name: str = "测试平台", **overrides) -> dict:
    payload = {"name": name}
    payload.update(overrides)
    response = client.post("/api/v1/platforms", json=payload, headers={"X-CSRF-Token": csrf_token})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def make_shift(client, csrf_token: str, work_date: str, start: str = "20:00", end: str = "02:00") -> dict:
    response = client.post(
        "/api/v1/shifts",
        json={"work_date": work_date, "start_time": start, "end_time": end},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def make_order(client, csrf_token: str, shift_date: str, platform_id: int, **overrides) -> dict:
    payload = {
        "shift_date": shift_date,
        "platform_id": platform_id,
        "accepted_time": "21:00",
        "completed_time": "21:40",
        "amount": "50.00",
    }
    payload.update(overrides)
    # 如果覆写了接单时间，就不要保留旧的默认完成时间
    if "accepted_time" in overrides and "completed_time" not in overrides:
        payload.pop("completed_time", None)
    response = client.post("/api/v1/orders", json=payload, headers={"X-CSRF-Token": csrf_token})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def make_expense_category(client, csrf_token: str, name: str = "油费", **overrides) -> dict:
    payload = {"name": name}
    payload.update(overrides)
    response = client.post("/api/v1/expense-categories", json=payload, headers={"X-CSRF-Token": csrf_token})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def make_expense(client, csrf_token: str, category_id: int, occurred_date: str, **overrides) -> dict:
    payload = {
        "category_id": category_id,
        "occurred_date": occurred_date,
        "amount": "20.00",
    }
    payload.update(overrides)
    response = client.post("/api/v1/expenses", json=payload, headers={"X-CSRF-Token": csrf_token})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def make_card_type(client, csrf_token: str, name: str = "免佣卡", **overrides) -> dict:
    payload = {"name": name}
    payload.update(overrides)
    response = client.post("/api/v1/card-types", json=payload, headers={"X-CSRF-Token": csrf_token})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def make_discount_tier(client, csrf_token: str, name: str = "九折档", **overrides) -> dict:
    payload = {"name": name}
    payload.update(overrides)
    response = client.post("/api/v1/discount-tiers", json=payload, headers={"X-CSRF-Token": csrf_token})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def make_card(client, csrf_token: str, platform_id: int, purchased_date: str, expires_date: str, **overrides) -> dict:
    payload = {
        "platform_id": platform_id,
        "purchased_date": purchased_date,
        "expires_date": expires_date,
    }
    payload.update(overrides)
    response = client.post("/api/v1/cards", json=payload, headers={"X-CSRF-Token": csrf_token})
    assert response.status_code == 200, response.text
    return response.json()["data"]
