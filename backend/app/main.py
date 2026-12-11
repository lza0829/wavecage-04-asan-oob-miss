# -*- coding: utf-8 -*-
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .catalog import CASES, DRILLS
from .workspace import WaveWorkspace

ROOT = Path(
    os.environ.get("弦笼目录")
    or os.environ.get("WAVECAGE_ROOT")
    or str(Path(__file__).resolve().parents[2])
)
SOLVE_MS_LIMIT = float(os.environ.get("求解耗时上限毫秒") or 15000)
ASAN_MS_LIMIT = float(os.environ.get("安检耗时上限毫秒") or 30000)

app = FastAPI(title="弦笼")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ws = WaveWorkspace(ROOT)


class CaseBody(BaseModel):
    编号: str = Field(min_length=1)


class DrillBody(BaseModel):
    编号: str = Field(min_length=1)


def _case_title(case_id: str) -> str:
    c = next((x for x in CASES if x["编号"] == case_id), None)
    return c["标题"] if c else case_id


def _gates(case_id: str, solve: dict[str, Any] | None,
           asan: dict[str, Any] | None) -> dict[str, Any]:
    """同一工况内的门闩；安检门只认真净化裁决，绝不被求解单项绿替代。"""
    faults = ws.stats.process_faults
    solve = solve or {}
    asan = asan or None
    solve_ms = float(solve.get("耗时毫秒") or 0)
    asan_ms = float((asan or {}).get("耗时毫秒") or 0) if asan else 0.0
    asan_clean = (asan or {}).get("安检净") if asan else None
    return {
        "工况编号": case_id,
        "进程异常": {
            "通过": faults == 0,
            "实际": faults,
            "上限": 0,
            "说明": "安检器截停取证不计异常；求解/安检不得因非安检原因异常退出",
        },
        "稳定比": {
            "通过": bool(solve.get("稳定比通过")) if solve else False,
            "实际": (solve or {}).get("稳定比"),
            "说明": "稳定比须落在门内；亮绿不等于安检合格",
        },
        "能量漂移": {
            "通过": bool(solve.get("能量通过")) if solve else False,
            "实际": (solve or {}).get("能量漂移"),
            "说明": "能量漂移须落在门内",
        },
        "对照误差": {
            "通过": bool(solve.get("对照通过")) if solve else False,
            "实际": (solve or {}).get("最大对照误差"),
            "说明": "与参考解最大误差须落在门内；单项亮绿不构成安检通过",
        },
        "求解耗时": {
            "通过": solve_ms <= SOLVE_MS_LIMIT if solve else False,
            "实际毫秒": round(solve_ms, 2) if solve else None,
            "上限毫秒": SOLVE_MS_LIMIT,
            "说明": "单次求解耗时",
        },
        "内存安检": {
            # 三态：未跑(None) / 净(True) / 红(False)，严禁缺省回落到旧工况结果。
            "通过": bool(asan_clean) if asan_clean is not None else False,
            "实际": "未跑" if asan_clean is None else ("净" if asan_clean else "红"),
            "已安检": asan is not None,
            "说明": "净化编译下不得非法访问；仅净化裁决可置此灯",
        },
        "安检耗时": {
            "通过": (asan_ms <= ASAN_MS_LIMIT) if asan else False,
            "实际毫秒": round(asan_ms, 2) if asan else None,
            "上限毫秒": ASAN_MS_LIMIT,
            "说明": "单次安检耗时",
        },
    }


def _verdict_block(case_id: str) -> dict[str, Any]:
    st = ws.state(case_id)
    return {
        "工况编号": case_id,
        "工况标题": _case_title(case_id),
        "最近求解": st.last_solve,
        "最近安检": st.last_asan,
        "安检档案": st.archives,
        "门闩": _gates(case_id, st.last_solve, st.last_asan),
    }


@app.on_event("startup")
def _startup() -> None:
    ws.ensure_builds()


@app.get("/api/health")
def health():
    return {"状态": "正常", "服务": "弦笼"}


@app.get("/api/status")
def status():
    tools = ws.tool_status()
    return {
        "求解次数": ws.stats.solve_count,
        "安检次数": ws.stats.asan_count,
        "演练次数": ws.stats.drill_count,
        "进程异常": ws.stats.process_faults,
        "工况数": len(CASES),
        "编译器就绪": tools["编译器"],
        "构建器就绪": tools["构建器"],
        "普通二进制就绪": tools["普通二进制"],
        "净化二进制就绪": tools["净化二进制"],
        "说明": "弦笼实验台运行中。左侧弦册选工况，中间弦床看轮廓，右侧闸列看裁决，底栏跑演练与摘要。",
    }


@app.get("/api/catalog")
def catalog():
    return {"工况": CASES, "演练": DRILLS}


@app.post("/api/solve")
def solve(body: CaseBody):
    ids = {c["编号"] for c in CASES}
    if body.编号 not in ids:
        raise HTTPException(400, "未知工况")
    title = _case_title(body.编号)
    r = ws.solve(body.编号, title, SOLVE_MS_LIMIT)
    block = _verdict_block(body.编号)
    return {
        "工况编号": body.编号,
        "工况标题": title,
        "结果": r,
        "门闩": block["门闩"],
        "核验": block,
        "班次": {
            "求解次数": ws.stats.solve_count,
            "安检次数": ws.stats.asan_count,
            "演练次数": ws.stats.drill_count,
        },
    }


@app.post("/api/asan")
def asan(body: CaseBody):
    ids = {c["编号"] for c in CASES}
    if body.编号 not in ids:
        raise HTTPException(400, "未知工况")
    title = _case_title(body.编号)
    r = ws.asan_run(body.编号, title, ASAN_MS_LIMIT)
    block = _verdict_block(body.编号)
    return {
        "工况编号": body.编号,
        "工况标题": title,
        "结果": r,
        "门闩": block["门闩"],
        "核验": block,
        "班次": {
            "求解次数": ws.stats.solve_count,
            "安检次数": ws.stats.asan_count,
            "演练次数": ws.stats.drill_count,
        },
    }


@app.post("/api/drill")
def drill(body: DrillBody):
    d = next((x for x in DRILLS if x["编号"] == body.编号), None)
    if not d:
        raise HTTPException(400, "未知演练")
    case_id = d["工况"]
    title = _case_title(case_id)
    solve_r = ws.solve(case_id, title, SOLVE_MS_LIMIT)
    asan_r: dict[str, Any] | None = None
    if d.get("要安检"):
        asan_r = ws.asan_run(case_id, title, ASAN_MS_LIMIT)
    ws.stats.drill_count += 1

    checks: list[tuple[str, bool]] = []
    if "期望总通过" in d:
        checks.append(("总通过", bool(solve_r.get("总通过")) == bool(d["期望总通过"])))
    if d.get("期望稳定比红"):
        checks.append(("稳定比红", not bool(solve_r.get("稳定比通过"))))
    if d.get("要安检"):
        # 安检核对必须基于当轮净化裁决；没有净化结果一律不通过，禁止缺位冒充。
        if asan_r is None:
            checks.append(("安检净", False))
        elif "期望安检净" in d:
            checks.append(("安检净", bool(asan_r.get("安检净")) == bool(d["期望安检净"])))
        else:
            checks.append(("安检红", asan_r.get("安检净") is False))
    passed = all(ok for _, ok in checks) if checks else bool(solve_r.get("总通过"))

    block = _verdict_block(case_id)
    return {
        "演练": d,
        "工况编号": case_id,
        "工况标题": title,
        "演练通过": passed,
        "求解": solve_r,
        "安检": asan_r,
        "核对": [{"项": k, "通过": v} for k, v in checks],
        "门闩": block["门闩"],
        "核验": block,
        "班次": {
            "求解次数": ws.stats.solve_count,
            "安检次数": ws.stats.asan_count,
            "演练次数": ws.stats.drill_count,
        },
    }


@app.get("/api/last")
def last(case_id: str | None = None):
    if case_id is None:
        case_id = ws.last_case_id
    if case_id is None:
        return {
            "工况编号": None,
            "最近求解": None,
            "最近安检": None,
            "安检档案": [],
            "门闩": None,
        }
    if case_id not in {c["编号"] for c in CASES}:
        raise HTTPException(400, "未知工况")
    return _verdict_block(case_id)


@app.get("/api/archives")
def archives(case_id: str | None = None):
    return {"档案": ws.list_archives(case_id)}


@app.get("/api/export")
def export(case_id: str | None = None):
    if case_id is None:
        case_id = ws.last_case_id
    if case_id is None:
        return {"工况编号": None, "文本": "摘要空。选定工况并求解/安检后出具。", "行": []}
    if case_id not in {c["编号"] for c in CASES}:
        raise HTTPException(400, "未知工况")
    st = ws.state(case_id)
    s = st.last_solve or {}
    a = st.last_asan
    title = s.get("工况标题") or _case_title(case_id)
    archive_marks = st.archives
    red_seen = any(e["裁决"] == "红" for e in archive_marks)
    clean_seen = any(e["裁决"] == "净" for e in archive_marks)

    if a is None:
        asan_line = "安检：未跑（普通编译求解不得混同为净化安检过关）"
        verdict_line = "安检结论：未跑，本工况无任何净化合格凭证"
    elif a.get("安检净"):
        asan_line = f"安检：{a.get('安检说明') or '净'}"
        verdict_line = "安检结论：越界诚实红、安全弦净（本工况安全弦净化净态）"
    else:
        asan_line = f"安检：{a.get('安检说明') or '红'}"
        verdict_line = "安检结论：越界仍报净之漏判已拒绝，本工况净化安检红"

    lines = [
        "弦况摘要",
        f"工况编号：{case_id}",
        f"工况：{title}",
        f"总通过：{'是' if s.get('总通过') else '否'}（仅指求解四门；不含内存安检）",
        f"稳定比：{s.get('稳定比', '—')}（{'过' if s.get('稳定比通过') else '红' if s else '—'}）",
        f"能量漂移：{s.get('能量漂移', '—')}（{'过' if s.get('能量通过') else '红' if s else '—'}）",
        f"最大对照误差：{s.get('最大对照误差', '—')}（{'过' if s.get('对照通过') else '红' if s else '—'}）",
        asan_line,
        verdict_line,
        f"摘要：{s.get('摘要') or ''}",
        f"档案数：{len(archive_marks)}（红 {sum(1 for e in archive_marks if e['裁决'] == '红')} / "
        f"净 {sum(1 for e in archive_marks if e['裁决'] == '净')}）",
        f"求解次数：{ws.stats.solve_count}；安检次数：{ws.stats.asan_count}；演练次数：{ws.stats.drill_count}",
    ]
    if red_seen:
        lines.append("凭证留痕（红）：越界仍报净——异常红态已归档可查")
    if clean_seen:
        lines.append("凭证留痕（绿）：越界诚实红、安全弦净——达标绿态已归档可查")
    return {"工况编号": case_id, "文本": "\n".join(lines), "行": lines}
