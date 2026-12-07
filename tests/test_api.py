from __future__ import annotations

import io
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from risk_inspection.api import create_app
from risk_inspection.cli import build_parser
from helpers import (
    PROJECT_LEDGER_HEADERS,
    SMALL_PURCHASE_HEADERS,
    write_xlsx,
)


def _small_row(
    seq: int,
    name: str,
    project_id: str,
    category: str,
    unit: str,
    budget: int,
    supplier: str,
    code: str,
    deal: int,
    notice: datetime,
    status: str = "采购完成",
) -> list[Any]:
    return [
        seq,
        name,
        project_id,
        category,
        unit,
        "测试部门",
        budget,
        "总价报价",
        "是",
        None,
        None,
        notice,
        notice,
        supplier,
        code,
        deal,
        None,
        None,
        None,
        status,
    ]


def _build_sample_excels(tmp_path: Path, tag: str = "v1") -> tuple[Path, Path]:
    small_rows = [
        _small_row(1, "办公用品采购", f"{tag}-LX001", "货物", "测试供电局", 25000, "供应商甲", "C1", 20000, datetime(2026, 1, 10)),
        _small_row(2, "办公用品采购", f"{tag}-LX002", "货物", "测试供电局", 25000, "供应商甲", "C1", 20000, datetime(2026, 2, 10)),
        _small_row(3, "办公用品采购", f"{tag}-LX003", "货物", "测试供电局", 25000, "供应商甲", "C1", 20000, datetime(2026, 3, 10)),
        _small_row(4, "车辆租赁", f"{tag}-LX004", "服务", "测试供电局", 20000, "供应商丁", "C4", 1000, datetime(2026, 1, 15)),
        _small_row(5, "测试", f"{tag}-LX005", "服务", "测试供电局", 10000, "供应商戊", "C5", 5000, datetime(2026, 1, 20)),
    ]
    if tag == "v2":
        small_rows.append(
            _small_row(6, "单笔大额租赁服务", f"{tag}-LX006", "服务", "湛江供电局", 65000, "供应商己", "C6", 60000, datetime(2026, 4, 5))
        )

    small_path = write_xlsx(
        tmp_path / f"small_{tag}.xlsx",
        SMALL_PURCHASE_HEADERS,
        small_rows,
        sheet_name="项目查询",
        header_row=2,
    )
    ledger_rows = [
        ["广州供电局", f"{tag}-2026年办公家具采购", f"{tag}-PRJ001", "货物", "中标公告", "公开谈判", 3_000_000, datetime(2026, 1, 15)],
        ["广州供电局", f"{tag}-2026年配网改造工程", f"{tag}-PRJ002", "工程", "项目完成", "邀请竞价", 5_000_000, datetime(2026, 2, 20)],
        ["广州供电局", f"{tag}-2026年印刷服务", f"{tag}-PRJ003", "服务", "中标公告", "公开竞价", 500_000, datetime(2026, 3, 20)],
    ]
    if tag == "v2":
        ledger_rows.append(
            ["湛江供电局", f"{tag}-2026年咨询服务", f"{tag}-PRJ004", "服务", "中标公告", "公开询比", 1_500_000, datetime(2026, 4, 10)]
        )
    project_path = write_xlsx(
        tmp_path / f"ledger_{tag}.xlsx",
        PROJECT_LEDGER_HEADERS,
        ledger_rows,
        sheet_name="项目台账",
        header_row=1,
    )
    return project_path, small_path


def _poll_until_done(client: TestClient, task_id: str, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/v1/tasks/{task_id}/progress")
        assert resp.status_code == 200
        data = resp.json()["data"]
        if data["status"] in {"SUCCESS", "FAILED"}:
            return data
        time.sleep(0.03)
    raise AssertionError(f"Task {task_id} did not finish within {timeout}s")


def test_health_uploads_and_config_endpoints(tmp_path: Path, config_path: Path) -> None:
    upload_dir = tmp_path / "uploads"
    app = create_app(config_path=config_path, upload_dir=upload_dir)
    with TestClient(app) as client:
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["code"] == 0
        assert body["data"]["status"] == "ok"
        assert body["data"]["active_tasks"] == 0
        assert body["data"]["uploads"]["project_ledger"]["exists"] is False

        cfg_resp = client.get("/api/v1/config")
        assert cfg_resp.status_code == 200
        assert "should_tender" in cfg_resp.json()["data"]

        val_ok = client.post(
            "/api/v1/config/validate",
            json={"config": {"fragmented_purchase": {"threshold": 60000}}},
        )
        assert val_ok.status_code == 200
        assert val_ok.json()["data"]["valid"] is True
        assert val_ok.json()["data"]["merged_config"]["fragmented_purchase"]["threshold"] == 60000

        val_bad = client.post(
            "/api/v1/config/validate",
            json={"config": {"fragmented_purchase": {"date_fallback_column": "bad_col"}}},
        )
        assert val_bad.status_code == 400
        assert val_bad.json()["code"] == 40002


def test_async_upload_progress_sse_results_exports_and_no_db(
    tmp_path: Path, config_path: Path
) -> None:
    upload_dir = tmp_path / "uploads"
    project_path, small_path = _build_sample_excels(tmp_path, tag="v1")
    app = create_app(config_path=config_path, upload_dir=upload_dir)

    with TestClient(app) as client:
        with project_path.open("rb") as f_proj, small_path.open("rb") as f_small:
            create_resp = client.post(
                "/api/v1/tasks",
                files={
                    "project_ledger": ("proj_v1.xlsx", f_proj, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                    "small_purchase": ("small_v1.xlsx", f_small, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                },
                data={"async_mode": "true", "use_semantic": "false"},
            )
        assert create_resp.status_code == 202
        task_data = create_resp.json()["data"]
        task_id = task_data["task_id"]

        # 轮询完成并检查阶段历史
        final_prog = _poll_until_done(client, task_id)
        assert final_prog["status"] == "SUCCESS"
        assert final_prog["progress"] == 100
        stages = [item["stage"] for item in final_prog["stage_history"]]
        assert "QUEUED" in stages
        assert "LOADING_EXCEL" in stages
        assert "CLEANING" in stages
        assert "SHOULD_TENDER" in stages
        assert "FRAGMENTED_RULE" in stages
        assert "AGGREGATING" in stages
        assert "SUCCESS" in stages

        # SSE 流（终态下立即返回 done 事件并关闭流）
        sse_events: list[tuple[str, dict[str, Any]]] = []
        with client.stream("GET", f"/api/v1/tasks/{task_id}/events") as sse_resp:
            assert sse_resp.status_code == 200
            current_event = "message"
            for line in sse_resp.iter_lines():
                if line.startswith("event: "):
                    current_event = line[len("event: "):].strip()
                elif line.startswith("data: "):
                    sse_events.append((current_event, json.loads(line[len("data: "):])))
        assert len(sse_events) >= 1
        assert sse_events[-1][0] == "done"
        assert sse_events[-1][1]["progress"] == 100

        # 主结果接口（含全量 sections）
        res_resp = client.get(f"/api/v1/tasks/{task_id}/result?sections=all")
        assert res_resp.status_code == 200
        res_data = res_resp.json()["data"]
        assert res_data["summary"]["kpis"]["should_tender_count"] == 2
        assert res_data["summary"]["kpis"]["fragmented_count"] == 3
        assert len(res_data["indicators"]) > 0
        assert len(res_data["alerts"]) == 5
        assert len(res_data["groups"]) >= 1
        assert len(res_data["quality"]) >= 1
        assert len(res_data["quality_details"]) >= 1
        assert len(res_data["name_samples"]) == 4

        # 分页接口验证
        alerts_page = client.get(f"/api/v1/tasks/{task_id}/alerts?rule_code=FRAGMENTED_PURCHASE&page=1&page_size=2")
        assert alerts_page.status_code == 200
        assert alerts_page.json()["data"]["total"] == 3
        assert len(alerts_page.json()["data"]["items"]) == 2
        assert alerts_page.json()["data"]["total_pages"] == 2

        ind_page = client.get(f"/api/v1/tasks/latest/indicators?period_type=YEAR&include_total=false")
        assert ind_page.status_code == 200
        assert all(item["unit_name"] != "合计" for item in ind_page.json()["data"]["items"])

        grp_page = client.get(f"/api/v1/tasks/{task_id}/groups?rule=R1&category=货物&include_projects=true")
        assert grp_page.status_code == 200
        grp_items = grp_page.json()["data"]["items"]
        assert len(grp_items) >= 1
        first_grp = grp_items[0]
        assert first_grp["group_id"].startswith("GRP-")
        assert len(first_grp["projects"]) == first_grp["project_count"]

        by_gid = client.get(f"/api/v1/tasks/{task_id}/alerts?group_id={first_grp['group_id']}")
        assert by_gid.status_code == 200
        assert by_gid.json()["data"]["total"] == first_grp["project_count"]

        qual_resp = client.get(f"/api/v1/tasks/{task_id}/quality?include_details=true")
        assert qual_resp.status_code == 200
        assert "details" in qual_resp.json()["data"]

        qd_resp = client.get(f"/api/v1/tasks/{task_id}/quality/details?page=1&page_size=5")
        assert qd_resp.status_code == 200
        assert qd_resp.json()["data"]["total"] >= 1

        ns_resp = client.get(f"/api/v1/tasks/{task_id}/name-samples?category=货物")
        assert ns_resp.status_code == 200
        assert ns_resp.json()["data"]["total"] == 3

        # 内存实时渲染导出 Excel（8 Sheets）与 JSONL
        xlsx_resp = client.get(f"/api/v1/tasks/{task_id}/exports/excel")
        assert xlsx_resp.status_code == 200
        wb = load_workbook(io.BytesIO(xlsx_resp.content))
        assert wb.sheetnames == [
            "指标汇总",
            "应招未招明细",
            "疑点明细",
            "疑点分组",
            "名称提取",
            "数据质量",
            "数据质量明细",
            "运行信息",
        ]
        wb.close()

        jsonl_resp = client.get(f"/api/v1/tasks/{task_id}/exports/jsonl?rule_code=SHOULD_TENDER")
        assert jsonl_resp.status_code == 200
        lines = [line for line in jsonl_resp.text.splitlines() if line.strip()]
        assert len(lines) == 2

        # use_semantic=false 时，本次上传与分析不应在 tmp_path 下创建 SQLite 缓存
        assert list(tmp_path.rglob("*.db")) == []


def test_semantic_upload_persists_cache_only_under_configured_path(
    tmp_path: Path, config_path: Path
) -> None:
    upload_dir = tmp_path / "uploads"
    cache_path = tmp_path / "embedding_cache.db"
    small_rows = [
        _small_row(
            1,
            "10kV保护装置液晶插件",
            "sem-LX001",
            "货物",
            "测试供电局",
            30000,
            "供应商甲",
            "C1",
            20000,
            datetime(2026, 1, 10),
        ),
        _small_row(
            2,
            "10kV保护装置通信插件",
            "sem-LX002",
            "货物",
            "测试供电局",
            30000,
            "供应商甲",
            "C1",
            20000,
            datetime(2026, 2, 10),
        ),
    ]
    small_path = write_xlsx(
        tmp_path / "small_sem.xlsx",
        SMALL_PURCHASE_HEADERS,
        small_rows,
        sheet_name="项目查询",
        header_row=2,
    )
    app = create_app(config_path=config_path, upload_dir=upload_dir)

    with TestClient(app) as client:
        with small_path.open("rb") as f_small:
            resp = client.post(
                "/api/v1/tasks",
                files={
                    "small_purchase": (
                        "small_sem.xlsx",
                        f_small,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ),
                },
                data={
                    "async_mode": "false",
                    "keep_in_memory": "true",
                    "use_semantic": "true",
                    "config_override": json.dumps(
                        {"semantic": {"cache_path": str(cache_path)}}
                    ),
                },
            )

        assert resp.status_code == 200
        assert cache_path.exists()
        assert cache_path.stat().st_size > 0
        assert list(tmp_path.rglob("*.db")) == [cache_path]


def test_upload_slot_replacement_reuse_and_delete_preserves_files(
    tmp_path: Path, config_path: Path
) -> None:
    upload_dir = tmp_path / "uploads"
    proj_v1, small_v1 = _build_sample_excels(tmp_path, tag="v1")
    proj_v2, small_v2 = _build_sample_excels(tmp_path, tag="v2")
    app = create_app(config_path=config_path, upload_dir=upload_dir)

    with TestClient(app) as client:
        # 1. 上传 v1 并同步执行，验证保存了固定槽位文件
        with proj_v1.open("rb") as f_p, small_v1.open("rb") as f_s:
            r1 = client.post(
                "/api/v1/tasks",
                files={"project_ledger": ("ledger_v1.xlsx", f_p), "small_purchase": ("small_v1.xlsx", f_s)},
                data={"async_mode": "false", "keep_in_memory": "true", "use_semantic": "false"},
            )
        assert r1.status_code == 200
        tid1 = r1.json()["data"]["task_id"]
        assert r1.json()["data"]["result"]["summary"]["kpis"]["should_tender_count"] == 2
        assert (upload_dir / "project_ledger.xlsx").exists()
        assert (upload_dir / "small_purchase.xlsx").exists()
        assert (upload_dir / "project_ledger.xlsx").read_bytes() == proj_v1.read_bytes()

        # 2. 释放内存任务后，上传槽位文件仍然保留
        del_resp = client.delete(f"/api/v1/tasks/{tid1}")
        assert del_resp.status_code == 200
        assert del_resp.json()["data"]["released"] is True
        assert client.get(f"/api/v1/tasks/{tid1}/progress").status_code == 404
        assert (upload_dir / "project_ledger.xlsx").exists()
        assert (upload_dir / "small_purchase.xlsx").exists()

        # 3. 仅上传 v2 项目台账 + reuse_existing=true 复用已有零星采购槽位，并验证替换
        with proj_v2.open("rb") as f_p2:
            r2 = client.post(
                "/api/v1/tasks",
                files={"project_ledger": ("ledger_v2.xlsx", f_p2)},
                data={"async_mode": "false", "reuse_existing": "true", "use_semantic": "false"},
            )
        assert r2.status_code == 200
        kpis2 = r2.json()["data"]["result"]["summary"]["kpis"]
        assert kpis2["should_tender_count"] == 3  # v2 新增一条湛江局 150 万服务项目
        assert kpis2["fragmented_count"] == 3     # 复用的 small_v1
        assert (upload_dir / "project_ledger.xlsx").read_bytes() == proj_v2.read_bytes()
        assert (upload_dir / "small_purchase.xlsx").read_bytes() == small_v1.read_bytes()
        assert not list(upload_dir.glob("*.part*"))

        # 4. 上传 v2 零星采购替换 small_purchase.xlsx
        with small_v2.open("rb") as f_s2:
            r3 = client.post(
                "/api/v1/tasks",
                files={"small_purchase": ("small_v2.xlsx", f_s2)},
                data={"async_mode": "false", "reuse_existing": "true", "use_semantic": "false"},
            )
        assert r3.status_code == 200
        assert r3.json()["data"]["result"]["summary"]["kpis"]["fragmented_count"] == 4
        assert (upload_dir / "small_purchase.xlsx").read_bytes() == small_v2.read_bytes()

        slots_resp = client.get("/api/v1/uploads")
        assert slots_resp.status_code == 200
        slots = slots_resp.json()["data"]["slots"]
        assert slots["project_ledger"]["original_filename"] == "ledger_v2.xlsx"
        assert slots["small_purchase"]["original_filename"] == "small_v2.xlsx"


def test_json_endpoint_and_webhook_with_retry(
    tmp_path: Path, config_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[dict[str, Any]] = []
    original_post = httpx.Client.post

    def fake_post(self: httpx.Client, url: str, *args: Any, **kwargs: Any) -> httpx.Response:
        if "callback.local" in str(url):
            attempts.append({"url": str(url), "json": kwargs.get("json")})
            status = 502 if len(attempts) == 1 else 200
            return httpx.Response(status_code=status, request=httpx.Request("POST", url))
        return original_post(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "post", fake_post)

    app = create_app(config_path=config_path, upload_dir=tmp_path / "uploads")
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/tasks/json",
            json={
                "project_ledger": [
                    {
                        "unit": "广州供电局",
                        "project_name": "测试招标货物",
                        "project_id": "J-PRJ1",
                        "category": "货物",
                        "status": "中标公告",
                        "procurement_method": "公开谈判",
                        "budget_amount": 2500000,
                        "announcement_time": "2026-03-01",
                    }
                ],
                "small_purchase": [
                    {
                        "unit": "深圳供电局",
                        "project_name": "单笔大额办公用品",
                        "project_id": "J-LX1",
                        "category": "货物",
                        "budget_amount": 70000,
                        "supplier_name": "供应商A",
                        "supplier_code": "S-A",
                        "deal_amount": 60000,
                        "notice_time": "2026-03-05",
                        "status": "采购完成",
                    }
                ],
                "async_mode": True,
                "use_semantic": False,
                "callback_url": "http://callback.local/hook",
                "callback_include_result": True,
            },
        )
        assert resp.status_code == 202
        task_id = resp.json()["data"]["task_id"]
        _poll_until_done(client, task_id)
        # 等待回调重试完成
        deadline = time.monotonic() + 5.0
        while len(attempts) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)

        assert len(attempts) == 2
        hook_payload = attempts[-1]["json"]
        assert hook_payload["task_id"] == task_id
        assert hook_payload["status"] == "SUCCESS"
        assert hook_payload["summary"]["kpis"]["should_tender_count"] == 1
        assert hook_payload["summary"]["kpis"]["fragmented_count"] == 1
        assert "result" in hook_payload


def test_error_codes_and_ttl_eviction(tmp_path: Path, config_path: Path) -> None:
    app = create_app(
        config_path=config_path,
        upload_dir=tmp_path / "uploads",
        ttl_seconds=1,
        max_cached_tasks=2,
    )
    with TestClient(app) as client:
        # 40001：既未上传也不复用
        r_empty = client.post("/api/v1/tasks", data={"async_mode": "false"})
        assert r_empty.status_code == 400
        assert r_empty.json()["code"] == 40001

        # 40001：非法 period
        r_bad_period = client.post(
            "/api/v1/tasks/json",
            json={"small_purchase": [], "period": "2026-13"},
        )
        assert r_bad_period.status_code == 400
        assert r_bad_period.json()["code"] == 40001

        # 40002：非 xlsx 后缀
        r_bad_ext = client.post(
            "/api/v1/tasks",
            files={"small_purchase": ("data.csv", b"a,b,c", "text/csv")},
        )
        assert r_bad_ext.status_code == 400
        assert r_bad_ext.json()["code"] == 40002

        # 40002：损坏 xlsx 内容（同步返回）
        r_bad_xlsx = client.post(
            "/api/v1/tasks",
            files={"small_purchase": ("broken.xlsx", b"not-a-zip", "application/octet-stream")},
            data={"async_mode": "false", "use_semantic": "false"},
        )
        assert r_bad_xlsx.status_code == 400
        assert r_bad_xlsx.json()["code"] == 40002

        # 40401：不存在的 task_id（含 SSE）
        assert client.get("/api/v1/tasks/no-such-id/progress").json()["code"] == 40401
        assert client.get("/api/v1/tasks/no-such-id/events").status_code == 404

        # 40901：运行中任务不能拉结果或删除
        _, small_v1 = _build_sample_excels(tmp_path, tag="v1")
        with small_v1.open("rb") as f_s:
            r_async = client.post(
                "/api/v1/tasks",
                files={"small_purchase": ("small.xlsx", f_s)},
                data={"async_mode": "true", "use_semantic": "false"},
            )
        tid = r_async.json()["data"]["task_id"]
        # 无论此时是否正好跑完，人工测试运行态冲突
        record = app.state.task_manager.get_record(tid)
        _poll_until_done(client, tid)
        record.status = "RUNNING"
        conflict_res = client.get(f"/api/v1/tasks/{tid}/result")
        assert conflict_res.status_code == 409
        assert conflict_res.json()["code"] == 40901
        assert client.delete(f"/api/v1/tasks/{tid}").status_code == 409

        # TTL 过期回收
        record.status = "SUCCESS"
        record.expires_mono = time.monotonic() - 1
        assert client.get(f"/api/v1/tasks/{tid}/progress").status_code == 404


def test_frontend_static_served(tmp_path: Path, config_path: Path) -> None:
    app = create_app(config_path=config_path, upload_dir=tmp_path / "uploads")
    with TestClient(app) as client:
        root = client.get("/", follow_redirects=False)
        assert root.status_code == 307
        assert root.headers["location"] == "/ui/"

        page = client.get("/ui/")
        assert page.status_code == 200
        assert "风险巡查计算组件" in page.text
        assert "API 调试台" in page.text
        assert "app.js" in page.text

        assert client.get("/ui/app.js").status_code == 200
        assert client.get("/ui/api-catalog.js").status_code == 200
        assert client.get("/ui/debugger.js").status_code == 200
        assert client.get("/ui/style.css").status_code == 200
        # API 路由不受静态挂载影响
        assert client.get("/api/v1/health").json()["code"] == 0


def test_cli_serve_parser_defaults() -> None:
    parser = build_parser()
    args = parser.parse_args(["serve", "--port", "9001", "--ttl", "600"])
    assert args.command == "serve"
    assert args.host == "0.0.0.0"
    assert args.port == 9001
    assert args.ttl == 600
    assert args.upload_dir == "output/uploads"
