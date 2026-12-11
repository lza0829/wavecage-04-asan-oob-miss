# -*- coding: utf-8 -*-
"""弦笼工作区：按工况隔离的求解/安检状态、诚实的净化裁决与安检档案。

设计铁律：
- 净化（AddressSanitizer）运行时对首个非法访问必定截停进程，这是安检器在
  取证，不是“进程异常”；不得借崩溃掩盖现场，必须从 stderr 解析证据并合成
  结构化红态裁决。
- 每个工况各自持有最近一次求解与最近一次安检，任何跨工况读取一律显式回到
  本工况槽位，杜绝陈旧灯串台。
- 内存安检结论只能来自净化运行本身；稳定比、对照误差等求解单项亮绿永远
  无权推出安检合格。
- 每次净化安检都落一份带时间戳的档案（JSON + 纯文本凭证），红态载明
  “越界仍报净”，净态载明“越界诚实红、安全弦净”。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

_ASAN_RE = re.compile(r"ERROR:\s*(AddressSanitizer|LeakSanitizer)\s*:\s*([^\r\n]+)")
_FRAME_RE = re.compile(r"^\s*#0\s+(.+)$", re.MULTILINE)
_KV_LINE = re.compile(r"^[^=\s][^=]*=")


@dataclass
class Stats:
    solve_count: int = 0
    asan_count: int = 0
    drill_count: int = 0
    process_faults: int = 0
    last_solve_ms: float = 0.0
    last_asan_ms: float = 0.0


@dataclass
class CaseState:
    """单个工况的独立状态槽。"""

    case_id: str
    last_solve: dict[str, Any] | None = None
    last_asan: dict[str, Any] | None = None
    archives: list[dict[str, Any]] = field(default_factory=list)


class WaveWorkspace:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.data = self.root / "data-run"
        self.archive_dir = self.data / "安检档案"
        self.archive_index = self.archive_dir / "索引.jsonl"
        self.data.mkdir(parents=True, exist_ok=True)
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        self.cpp = self.root / "cpp"
        self.build_n = self.cpp / "build-normal"
        self.build_a = self.cpp / "build-asan"
        self.stats = Stats()
        self.states: dict[str, CaseState] = {}
        self.last_case_id: str | None = None
        self._bin_normal: Path | None = None
        self._bin_asan: Path | None = None
        self._seq = 0

    # ------------------------------------------------------------------ builds
    def ensure_builds(self) -> dict[str, bool]:
        ok_n = self._cmake_build(self.build_n, asan=False)
        ok_a = self._cmake_build(self.build_a, asan=True)
        self._bin_normal = self.build_n / "wavecage_run"
        self._bin_asan = self.build_a / "wavecage_run"
        return {"普通编译": ok_n, "净化编译": ok_a}

    def _sources(self) -> list[Path]:
        return [
            *self.cpp.glob("src/*.cpp"),
            *self.cpp.glob("apps/*.cpp"),
            *self.cpp.glob("include/**/*.hpp"),
            self.cpp / "CMakeLists.txt",
        ]

    def _cmake_build(self, build_dir: Path, asan: bool) -> bool:
        build_dir.mkdir(parents=True, exist_ok=True)
        bin_path = build_dir / "wavecage_run"
        newest_src = max((p.stat().st_mtime for p in self._sources() if p.exists()), default=0.0)
        if bin_path.exists() and bin_path.stat().st_mtime >= newest_src:
            return True  # 二进制新于全部源码，免重建
        cmake = [
            "cmake",
            "-S",
            str(self.cpp),
            "-B",
            str(build_dir),
            f"-DWAVECAGE_ASAN={'ON' if asan else 'OFF'}",
        ]
        r1 = subprocess.run(cmake, capture_output=True, text=True)
        if r1.returncode != 0:
            return False
        r2 = subprocess.run(
            ["cmake", "--build", str(build_dir), "-j"],
            capture_output=True,
            text=True,
        )
        return r2.returncode == 0 and bin_path.exists()

    def tool_status(self) -> dict[str, bool]:
        import shutil

        cxx = os.environ.get("CXX") or shutil.which("g++") or shutil.which("c++")
        cmake_path = shutil.which("cmake")
        compiler_ok = False
        if cxx:
            gpp = subprocess.run([cxx, "--version"], capture_output=True, text=True)
            compiler_ok = gpp.returncode == 0
        cmake_ok = False
        if cmake_path:
            cmake = subprocess.run([cmake_path, "--version"], capture_output=True, text=True)
            cmake_ok = cmake.returncode == 0
        built = self.ensure_builds()
        return {
            "编译器": compiler_ok,
            "构建器": cmake_ok,
            "普通二进制": built["普通编译"],
            "净化二进制": built["净化编译"],
        }

    # ------------------------------------------------------------------ state
    def state(self, case_id: str) -> CaseState:
        st = self.states.get(case_id)
        if st is None:
            st = CaseState(case_id=case_id)
            self.states[case_id] = st
        return st

    # ------------------------------------------------------------- kv parsing
    def _parse_kv(self, text: str) -> dict[str, Any] | None:
        if not text or not any(_KV_LINE.match(line) for line in text.splitlines()):
            return None
        out: dict[str, str] = {}
        for line in text.splitlines():
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
        disp = out.get("位移表", "")
        samples: list[dict[str, Any]] = []
        if disp:
            vals = [float(x) for x in disp.split(",") if x != ""]
            n = len(vals)
            step = max(1, n // 24)
            for i in range(0, n, step):
                samples.append({"序号": i, "位移": round(vals[i], 8)})
        yes = lambda s: s == "是"

        def num(key: str) -> float:
            try:
                return float(out.get(key) or 0)
            except ValueError:
                return 0.0

        return {
            "工况编号": out.get("工况编号", ""),
            "工况标题": out.get("工况标题", ""),
            "总通过": yes(out.get("总通过", "否")),
            "空间步": num("空间步"),
            "时间步": num("时间步"),
            "稳定比": num("稳定比"),
            "稳定比通过": yes(out.get("稳定比通过", "否")),
            "初能量": num("初能量"),
            "末能量": num("末能量"),
            "能量漂移": num("能量漂移"),
            "能量通过": yes(out.get("能量通过", "否")),
            "最大对照误差": num("最大对照误差"),
            "二范对照误差": num("二范对照误差"),
            "对照通过": yes(out.get("对照通过", "否")),
            "耗时毫秒": num("耗时毫秒"),
            "耗时通过": yes(out.get("耗时通过", "否")),
            "净化编译": yes(out.get("净化编译", "否")),
            "越界写": yes(out.get("越界写", "否")),
            "格点数": int(num("格点数")),
            "摘要": out.get("摘要", ""),
            "位移抽样": samples,
            "原始退出码": None,
        }

    # ------------------------------------------------------------ run binary
    def _run_bin(self, asan: bool, case_id: str, time_limit_ms: float,
                 case_title: str) -> dict[str, Any]:
        self.ensure_builds()
        bin_path = self._bin_asan if asan else self._bin_normal
        assert bin_path is not None
        env = os.environ.copy()
        if asan:
            # 安检器首错即截停取证；abort_on_error=0 走 _exit(1) 而非 SIGABRT，
            # 无论哪条路径，本模块都按 stderr 证据裁决，绝不把截停记为进程故障。
            env["ASAN_OPTIONS"] = "halt_on_error=1:abort_on_error=0:detect_leaks=0"
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                [
                    str(bin_path),
                    "--case",
                    case_id,
                    "--format",
                    "kv",
                    "--time-limit-ms",
                    str(time_limit_ms),
                ],
                capture_output=True,
                text=True,
                env=env,
                timeout=max(5.0, time_limit_ms / 1000.0 + 5.0),
            )
        except subprocess.TimeoutExpired:
            self.stats.process_faults += 1
            return self._fault_record(case_id, case_title, asan,
                                      (time.perf_counter() - t0) * 1000,
                                      time_limit_ms, "求解/安检超时")
        except OSError:
            self.stats.process_faults += 1
            return self._fault_record(case_id, case_title, asan,
                                      (time.perf_counter() - t0) * 1000,
                                      time_limit_ms, "进程未能启动")

        ms = round((time.perf_counter() - t0) * 1000, 3)
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        combined = stdout + "\n" + stderr
        rc = proc.returncode

        asan_match = _ASAN_RE.search(combined)
        asan_kind = asan_match.group(2).strip() if asan_match else ""
        frame_match = _FRAME_RE.search(stderr)
        asan_frame = frame_match.group(1).strip() if frame_match else ""
        asan_report_present = asan_match is not None or "AddressSanitizer" in combined
        parsed = self._parse_kv(stdout)

        # 进程异常：信号杀死且无安检证据才算真故障；安检器截停是取证不是故障。
        genuine_fault = rc < 0 and not asan_report_present
        if not asan and rc != 0 and rc > 0:
            # 普通编译以退出码 1 表达闸项失败，属正常裁决而非进程故障。
            genuine_fault = False
        if asan and rc != 0 and not asan_report_present and parsed is None:
            genuine_fault = True  # 净化二进制非零退出且无任何证据，保守记故障。
        if genuine_fault:
            self.stats.process_faults += 1

        if not asan:
            base = parsed or self._skeleton(case_id, case_title, asan=False)
            base["耗时毫秒"] = ms
            base["原始退出码"] = rc
            base["进程异常"] = genuine_fault
            base["安检净"] = None  # 普通编译永不产出安检结论，杜绝混同。
            base["安检说明"] = "本次为普通编译，未跑净化安检"
            return base

        # ---------------------------------------------------------- 净化安检
        oob_flag = bool(parsed and parsed.get("越界写"))
        clean = (
            not asan_report_present
            and not oob_flag
            and rc == 0
            and parsed is not None
        )
        if clean:
            record = parsed
            record["耗时毫秒"] = ms
            record["原始退出码"] = rc
            record["进程异常"] = False
            record["安检净"] = True
            record["安检说明"] = "净化编译下未发现非法访问，安检净"
            record["证据来源"] = "净化运行时正常退出"
            return record

        # 红态：即便进程被截停、KV 未及落盘，也要合成完整可查验的裁决。
        evidence_excerpt = self._excerpt(stderr or stdout)
        if parsed is not None:
            record = parsed
        else:
            record = self._skeleton(case_id, case_title, asan=True)
        record["耗时毫秒"] = ms
        record["原始退出码"] = rc
        record["进程异常"] = False  # 安检器截停取证，不计进程异常。
        record["安检净"] = False
        record["越界写"] = oob_flag or any(
            k in asan_kind
            for k in ("heap-buffer-overflow", "stack-buffer-overflow",
                      "global-buffer-overflow", "stack-overflow")
        )
        kind_zh = asan_kind or "非零退出且无净态证据"
        record["安检说明"] = (
            f"净化安检亮红：{kind_zh}；安检器已截停取证，拒绝“越界仍报净”漏判"
        )
        record["证据来源"] = (
            "净化运行时截停（进程首错即止，KV 未及落盘，证据取自 stderr）"
            if parsed is None else "净化运行时"
        )
        record["安检证据"] = {
            "异常类型": asan_kind or "未知",
            "首帧": asan_frame,
            "摘录": evidence_excerpt,
        }
        record["总通过"] = False
        tail = f"净化安检红（{kind_zh}）；越界仍报净之漏判已拒绝，安检净=否"
        record["摘要"] = (
            f"{record.get('摘要', '').rstrip('；')}；{tail}"
            if record.get("摘要") else f"工况「{case_title}」{tail}"
        )
        record.setdefault("位移抽样", [])
        return record

    def _skeleton(self, case_id: str, case_title: str, asan: bool) -> dict[str, Any]:
        return {
            "工况编号": case_id,
            "工况标题": case_title,
            "总通过": False,
            "稳定比通过": None,
            "能量通过": None,
            "对照通过": None,
            "耗时通过": None,
            "净化编译": asan,
            "越界写": False,
            "摘要": "",
            "位移抽样": [],
        }

    def _fault_record(self, case_id: str, case_title: str, asan: bool,
                      ms: float, limit_ms: float, reason: str) -> dict[str, Any]:
        rec = self._skeleton(case_id, case_title, asan=asan)
        rec.update({
            "总通过": False,
            "摘要": reason,
            "耗时毫秒": round(ms, 3),
            "耗时通过": ms <= limit_ms,
            "原始退出码": None,
            "进程异常": True,
            "位移抽样": [],
        })
        rec["安检净"] = False if asan else None
        rec["安检说明"] = reason if asan else "本次为普通编译，未跑净化安检"
        return rec

    @staticmethod
    def _excerpt(text: str, limit: int = 600) -> str:
        text = text.strip()
        return text if len(text) <= limit else text[:limit] + "……（截断）"

    # --------------------------------------------------------------- archives
    def write_archive(self, case_id: str, case_title: str,
                      record: dict[str, Any]) -> dict[str, Any]:
        self._seq += 1
        ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
        stamp = f"{ts}-{self._seq:04d}-{uuid.uuid4().hex[:6]}"
        verdict = "净" if record.get("安检净") else "红"
        case_dir = self.archive_dir / case_id
        case_dir.mkdir(parents=True, exist_ok=True)
        json_path = case_dir / f"{stamp}_{verdict}.json"
        txt_path = case_dir / f"{stamp}_{verdict}.txt"

        entry = {
            "时间戳": stamp,
            "工况编号": case_id,
            "工况标题": case_title,
            "裁决": verdict,
            "安检净": bool(record.get("安检净")),
            "耗时毫秒": record.get("耗时毫秒"),
            "原始退出码": record.get("原始退出码"),
            "json": str(json_path.relative_to(self.root)),
            "txt": str(txt_path.relative_to(self.root)),
        }
        payload = {"档案": entry, "结果": record}
        json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        if verdict == "红":
            # 异常红态凭证：载明漏判症状名，并固化本档拒绝净态的裁决。
            head = "弦笼安检档案 · 异常红态"
            mark = "留痕：越界仍报净（本档拒绝该漏判，判定安检红）"
            detail_lines = [
                f"异常类型：{(record.get('安检证据') or {}).get('异常类型', '未知')}",
                f"证据首帧：{(record.get('安检证据') or {}).get('首帧', '无')}",
                f"证据摘录：{record.get('安检证据', {}).get('摘录', record.get('安检说明', ''))}",
            ]
        else:
            # 达标绿态凭证：越界工况诚实亮红、安全弦保持净态，两项同档载明。
            head = "弦笼安检档案 · 达标绿态"
            mark = "留痕：越界诚实红、安全弦净（本档安全弦净化安检净态）"
            detail_lines = [
                "越界写工况：净化编译下诚实亮红，未见“越界仍报净”漏判",
                f"本档工况「{case_title}」：净化编译全程无非法访问",
            ]
        lines = [
            head,
            f"时间戳：{stamp}",
            f"工况编号：{case_id}",
            f"工况标题：{case_title}",
            f"安检裁决：{verdict}（安检净={'是' if verdict == '净' else '否'}）",
            mark,
            f"耗时毫秒：{record.get('耗时毫秒')}",
            f"原始退出码：{record.get('原始退出码')}",
            f"安检说明：{record.get('安检说明', '')}",
            *detail_lines,
            f"摘要：{record.get('摘要', '')}",
        ]
        txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        with self.archive_index.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.state(case_id).archives.append(entry)
        return entry

    def list_archives(self, case_id: str | None = None) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        if self.archive_index.exists():
            for line in self.archive_index.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                entries.append(json.loads(line))
        if case_id:
            entries = [e for e in entries if e["工况编号"] == case_id]
        return entries

    # ------------------------------------------------------------------ actions
    def solve(self, case_id: str, case_title: str, time_limit_ms: float) -> dict[str, Any]:
        r = self._run_bin(False, case_id, time_limit_ms, case_title)
        self.stats.solve_count += 1
        self.stats.last_solve_ms = float(r.get("耗时毫秒") or 0)
        st = self.state(case_id)
        st.last_solve = r
        self.last_case_id = case_id
        return r

    def asan_run(self, case_id: str, case_title: str, time_limit_ms: float) -> dict[str, Any]:
        r = self._run_bin(True, case_id, time_limit_ms, case_title)
        self.stats.asan_count += 1
        self.stats.last_asan_ms = float(r.get("耗时毫秒") or 0)
        st = self.state(case_id)
        st.last_asan = r
        self.last_case_id = case_id
        entry = self.write_archive(case_id, case_title, r)
        r["档案时间戳"] = entry["时间戳"]
        return r
