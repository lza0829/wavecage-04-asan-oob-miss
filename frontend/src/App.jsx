import React, { useCallback, useEffect, useMemo, useState } from "react";

async function api(path, opts) {
  const r = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!r.ok) {
    const t = await r.text();
    throw new Error(t || r.statusText);
  }
  return r.json();
}

function Lamp({ ok, label }) {
  const cls = ok == null ? "lamp" : ok ? "lamp ok" : "lamp bad";
  const text = ok == null ? "未跑" : ok ? "过" : "红";
  return (
    <span className={cls}>
      <i />
      {label ? `${label}·${text}` : text}
    </span>
  );
}

function Meter({ title, value, ok, ratio }) {
  const cls = ["meter", ok == null ? "idle" : ok ? "ok" : "bad"].join(" ");
  const width = Math.max(0, Math.min(100, (ratio ?? (ok ? 1 : 0.15)) * 100));
  return (
    <div className={cls}>
      <div className="lab-row">
        <span>{title}</span>
        <Lamp ok={ok} />
      </div>
      <div className="val">{value ?? "—"}</div>
      <div className="bar">
        <i style={{ width: `${width}%` }} />
      </div>
    </div>
  );
}

function wavePath(samples) {
  if (!samples?.length) return "";
  let max = 1e-9;
  for (const s of samples) max = Math.max(max, Math.abs(s.位移 || 0));
  const w = 640;
  const h = 140;
  const mid = h / 2;
  return samples
    .map((s, i) => {
      const x = (i / Math.max(1, samples.length - 1)) * w;
      const y = mid - ((s.位移 || 0) / max) * (h * 0.42);
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

export default function App() {
  const [status, setStatus] = useState(null);
  const [catalog, setCatalog] = useState({ 工况: [], 演练: [] });
  const [caseId, setCaseId] = useState("sine_safe");
  const [drillId, setDrillId] = useState("drill_stable");
  const [block, setBlock] = useState(null);
  const [exportText, setExportText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [drillResult, setDrillResult] = useState(null);

  const solve = block?.最近求解;
  const asan = block?.最近安检;
  const memGate = block?.门闩?.内存安检;
  const samples = solve?.位移抽样 || [];
  const path = useMemo(() => wavePath(samples), [samples]);

  const currentCase = useMemo(
    () => (catalog.工况 || []).find((c) => c.编号 === caseId),
    [catalog, caseId],
  );

  // 一切视图都按当前工况编号取数；切换工况即整轮重读，杜绝跨工况陈旧灯。
  const refresh = useCallback(async (id) => {
    setErr("");
    const q = encodeURIComponent(id);
    const [st, cat, lt, ex, ar] = await Promise.all([
      api("/api/status"),
      api("/api/catalog"),
      api(`/api/last?case_id=${q}`),
      api(`/api/export?case_id=${q}`),
      api(`/api/archives?case_id=${q}`),
    ]);
    setStatus(st);
    setCatalog(cat);
    if (!lt.工况编号 || lt.工况编号 === id) {
      // /api/last 已含安检档案；以 /api/archives 最新列表兜底刷新同名字段。
      setBlock({ ...lt, 安检档案: ar.档案 || lt.安检档案 || [] });
    }
    setExportText(ex.文本 || "");
  }, []);

  useEffect(() => {
    refresh(caseId).catch((e) => setErr(String(e.message || e)));
  }, [refresh, caseId]);

  // 动作回执必须带工况编号且与当前选中一致，否则只信重读结果。
  const adopt = (r, id) => {
    if (r.工况编号 && r.工况编号 !== id) {
      return refresh(id);
    }
    if (r.核验) setBlock(r.核验);
  };

  const runSolve = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api("/api/solve", {
        method: "POST",
        body: JSON.stringify({ 编号: caseId }),
      });
      adopt(r, caseId);
      await refresh(caseId);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const runAsan = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api("/api/asan", {
        method: "POST",
        body: JSON.stringify({ 编号: caseId }),
      });
      adopt(r, caseId);
      await refresh(caseId);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const runDrill = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api("/api/drill", {
        method: "POST",
        body: JSON.stringify({ 编号: drillId }),
      });
      setDrillResult(r);
      // 演练作用在其自身工况；若与当前选中不同，弦册整轮切到演练工况。
      if (r.工况编号) setCaseId(r.工况编号);
      adopt(r, r.工况编号);
      await refresh(r.工况编号);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const g = block?.门闩 || {};
  const cflRatio = solve?.稳定比 != null ? Math.min(1, Number(solve.稳定比) / 1.2) : 0;
  const driftRatio =
    solve?.能量漂移 != null ? Math.min(1, 1 - Math.min(1, Number(solve.能量漂移) * 8)) : 0;
  const errRatio =
    solve?.最大对照误差 != null
      ? Math.min(1, 1 - Math.min(1, Number(solve.最大对照误差) * 40))
      : 0;

  const memOk = memGate?.已安检 ? memGate.实际 === "净" : null;
  const archives = block?.安检档案 || [];
  const redArchives = archives.filter((e) => e.裁决 === "红");
  const cleanArchives = archives.filter((e) => e.裁决 === "净");

  return (
    <div className="lab">
      <aside className="rail">
        <div className="rail-brand">
          <strong>弦笼</strong>
          <em>波动求解实验台</em>
        </div>

        <h3>弦册</h3>
        <ul className="case-list">
          {(catalog.工况 || []).map((c) => (
            <li key={c.编号}>
              <button
                type="button"
                className={caseId === c.编号 ? "on" : ""}
                onClick={() => setCaseId(c.编号)}
              >
                <span className="t">{c.标题}</span>
                <span className="s">
                  {c.边界} · {c.说明}
                </span>
              </button>
            </li>
          ))}
        </ul>

        <div className="rail-actions">
          <button type="button" className="primary" disabled={busy} onClick={runSolve}>
            推进求解
          </button>
          <button type="button" className="ghost" disabled={busy} onClick={runAsan}>
            净化安检
          </button>
          <button type="button" className="ghost" disabled={busy} onClick={() => refresh(caseId)}>
            重读弦况
          </button>
        </div>

        <div className="rail-meta">
          求解 {status?.求解次数 ?? 0} · 安检 {status?.安检次数 ?? 0} · 演练{" "}
          {status?.演练次数 ?? 0}
          <br />
          普通二进制 {status?.普通二进制就绪 ? "就绪" : "缺"} · 净化二进制{" "}
          {status?.净化二进制就绪 ? "就绪" : "缺"}
        </div>
      </aside>

      <main className="bench">
        <div className="bench-head">
          <div>
            <h2>{currentCase?.标题 || "未选工况"}</h2>
            <p>{currentCase?.说明 || "从左侧弦册点选一条弦。"}</p>
            <span className="id-chip">
              工况编号 {block?.工况编号 || caseId}
              {block?.工况编号 && block.工况编号 !== caseId ? "（与弦册不符，以回执为准重读）" : ""}
            </span>
          </div>
          <div className="bench-actions">
            <button
              type="button"
              className="ghost"
              disabled={busy}
              onClick={async () => {
                const ex = await api(`/api/export?case_id=${encodeURIComponent(caseId)}`);
                setExportText(ex.文本 || "");
              }}
            >
              写出弦况摘要
            </button>
          </div>
        </div>

        {err ? <div className="err">{err}</div> : null}

        <div className="string-stage">
          <div className="cap">
            <span>弦床 · 位移轮廓</span>
            <span>{solve ? `格点抽样 ${samples.length}` : "尚未推进"}</span>
          </div>
          <svg className="wave-svg" viewBox="0 0 640 140" preserveAspectRatio="none">
            <line className="axis" x1="0" y1="70" x2="640" y2="70" />
            {path ? <path d={path} /> : null}
          </svg>
        </div>

        {samples.length ? (
          <div className="sample-strip">
            {samples.slice(0, 12).map((s) => (
              <div key={s.序号}>
                #{s.序号}
                <b>{Number(s.位移).toFixed(4)}</b>
              </div>
            ))}
          </div>
        ) : (
          <div className="note">弦床空闲。选定工况后点「推进求解」，轮廓与抽样会落在这里。</div>
        )}

        <div className="note">{solve?.摘要 || status?.说明 || ""}</div>
      </main>

      <aside className="gates">
        <h3>闸列 · {block?.工况编号 || caseId}</h3>
        <Meter
          title="稳定比"
          value={solve?.稳定比 != null ? Number(solve.稳定比).toFixed(4) : null}
          ok={solve ? !!solve.稳定比通过 : null}
          ratio={solve ? (solve.稳定比通过 ? 0.85 : cflRatio) : 0}
        />
        <Meter
          title="能量漂移"
          value={solve?.能量漂移 != null ? Number(solve.能量漂移).toFixed(5) : null}
          ok={solve ? !!solve.能量通过 : null}
          ratio={solve ? (solve.能量通过 ? Math.max(0.35, driftRatio) : 0.2) : 0}
        />
        <Meter
          title="对照误差"
          value={solve?.最大对照误差 != null ? Number(solve.最大对照误差).toFixed(6) : null}
          ok={solve ? !!solve.对照通过 : null}
          ratio={solve ? (solve.对照通过 ? Math.max(0.4, errRatio) : 0.18) : 0}
        />
        <Meter
          title="内存安检"
          value={memGate ? memGate.实际 : null}
          ok={memOk}
          ratio={memOk == null ? 0 : memOk ? 1 : 0.25}
        />
        <Meter
          title="求解耗时"
          value={
            solve?.耗时毫秒 != null
              ? `${Number(solve.耗时毫秒).toFixed(1)} ms`
              : null
          }
          ok={g.求解耗时 ? !!g.求解耗时.通过 : solve ? !!solve.耗时通过 : null}
          ratio={solve ? 0.7 : 0}
        />
        <div className="note gate-note">
          {memGate?.已安检
            ? asan?.安检说明 || "安检已跑。"
            : "安检未跑：稳定比/对照亮绿不构成安检合格。闸列与弦床同轮同工况对照。"}
        </div>

        <div className="archive-box">
          <h4>安检档案（{archives.length}）</h4>
          {archives.length ? (
            <ul>
              {archives.slice(-6).map((e) => (
                <li key={e.时间戳} className={e.裁决 === "红" ? "bad" : "ok"}>
                  <b>{e.裁决}</b>
                  <span>{e.时间戳}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="gate-note">本工况尚无净化安检档案。</p>
          )}
          {redArchives.length ? (
            <p className="mark-bad">红态留痕：越界仍报净（已拒绝漏判并归档）</p>
          ) : null}
          {cleanArchives.length ? (
            <p className="mark-ok">绿态留痕：越界诚实红、安全弦净</p>
          ) : null}
        </div>
      </aside>

      <footer className="foot">
        <section>
          <h3>演练条</h3>
          <div className="drill-row">
            <select value={drillId} onChange={(e) => setDrillId(e.target.value)}>
              {(catalog.演练 || []).map((d) => (
                <option key={d.编号} value={d.编号}>
                  {d.标题}
                </option>
              ))}
            </select>
            <div className="foot-actions">
              <button type="button" className="primary" disabled={busy} onClick={runDrill}>
                跑演练
              </button>
            </div>
          </div>
          <p className="note" style={{ margin: 0 }}>
            {(catalog.演练 || []).find((d) => d.编号 === drillId)?.说明 || ""}
          </p>
          {drillResult ? (
            <>
              <p className="note" style={{ marginTop: "0.5rem" }}>
                「{drillResult.演练?.标题}」工况 {drillResult.工况编号} ·{" "}
                {drillResult.演练通过 ? "通过" : "未过"}
              </p>
              <ul className="checks">
                {(drillResult.核对 || []).map((k) => (
                  <li key={k.项} className={k.通过 ? "ok" : "bad"}>
                    {k.项}:{k.通过 ? "过" : "红"}
                  </li>
                ))}
              </ul>
              {drillResult.安检 ? (
                <p className={drillResult.安检.安检净 ? "mark-ok" : "mark-bad"}>
                  当轮内存安检：{drillResult.安检.安检净 ? "净" : "红"} ·{" "}
                  {drillResult.安检.安检说明}
                </p>
              ) : null}
            </>
          ) : null}
        </section>
        <section>
          <h3>弦况摘要 · {block?.工况编号 || caseId}</h3>
          <pre>{exportText || "摘要空。求解或写出后显示纯文本行。"}</pre>
        </section>
      </footer>
    </div>
  );
}
