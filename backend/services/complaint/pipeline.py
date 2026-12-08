"""客诉周报一键流水线 —— 服务层实现（scripts/complaint/run_weekly.py 是其 CLI 薄封装）。

执行顺序：归档入库 → 按字典重跑分类 → 重算批量簇/复发 → 计算指标 → 渲染 HTML → 导出 PDF。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Dict, Optional

from sqlalchemy.orm import Session

from services.complaint import config as C
from services.complaint import full_chain, metrics, problems, report
from services.complaint.ingest import ingest_file, refresh_derived

PDF_EXPORT_JS = Path(__file__).resolve().parents[2] / "scripts" / "complaint" / "pdf_export.js"


def export_pdf(html_path: Path, pdf_path: Path) -> bool:
    """调用本地 puppeteer 导出 PDF（打印媒体下先重绘图表，避免裁切）。"""
    if not PDF_EXPORT_JS.exists():
        print("[WARN] 缺少 pdf_export.js，跳过 PDF 导出")
        return False
    proc = subprocess.run(
        ["node", str(PDF_EXPORT_JS), str(html_path), str(pdf_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        print("[WARN] PDF 导出失败：", (proc.stderr or proc.stdout)[-400:])
        return False
    print((proc.stdout or "").strip())
    return True


def run(db: Session, file: Optional[str] = None, week: Optional[str] = None,
        pdf: bool = True) -> Dict:
    """周报流水线主入口。file 为空则不导新数据，仅按库内数据出报告。

    AI 主体本地识别先行，外部 LLM 仅作备用；流水线内**同步**执行
    （CLI 跑批需等待识别完成后再出报告）；API 导入路径由 ingest_file 起后台线程异步处理。
    """
    from services.complaint.llm_classify import run_llm_classify
    from services.complaint.rootcause import run_rootcause
    from services.complaint.rootcause_lib import auto_merge_similar, build_clusters
    from services.complaint.self_analysis import run_self_analysis

    info: Dict = {}
    if file:
        info = ingest_file(db, Path(file), run_llm=False)
        print(f"入库完成：新增 {info['inserted']} 条（跳过重复 {info['skipped_duplicate']}），"
              f"归档 {info['archive']}")
        sa = run_self_analysis(db, force=False, apply=True)
        print(f"AI 主体真实问题识别：{sa['applied']} 单（低置信 {sa['low']}），本地零外部 LLM")
        # 外部 LLM 降级为备用：只补 L1/L2 字典归类，失败不阻断主链
        try:
            rc = run_llm_classify(db, force=False)
            print(f"备用 LLM 归类：更新 {rc['updated']} 条（自动 {rc['auto']}，低置信 {rc['low_conf']}，"
                  f"失败 {rc['failed']}）；{rc['notice']}")
        except Exception as e:  # noqa: BLE001
            print(f"[WARN] 备用 LLM 归类失败，真实问题识别结果保留：{e}")
        refresh_derived(db, weeks=info.get("weeks") or None)
    else:
        refresh_derived(db)

    # 根因层（2026-11-03）：增量归纳 → 归并进根因库 → 跨桶消重
    # 根因是批量投诉识别与方案制定的基础数据，故放在指标计算之前，且失败不阻断周报
    try:
        rcs = run_rootcause(db, force=False)
        print(f"根因归纳：扫描 {rcs['scanned']} 单（已归纳 {rcs['ok']}，待人工 {rcs['low']}，"
              f"重写 {rcs['rewritten']}）；{rcs['notice']}")
        if rcs.get("saved"):
            cl = build_clusters(db)
            mg = auto_merge_similar(db)
            print(f"根因库：归并 {cl['assigned']} 单 → {len(cl['new_clusters'])} 簇"
                  f"（{cl['buckets']} 个桶）；跨桶消重合并 {mg.get('merged', 0)} 单")
    except Exception as e:  # 根因失败不阻断周报
        print(f"[WARN] 根因归纳异常: {e}")

    # 导入后全链补跑（唯一实现 full_chain，CLI 与页面异步导入共用）：
    # 问题点增量 → L2 闭集全量重建 → 台账扫描 → 已知/新增全量重判。
    # 顺序不可换；每步失败只记 WARN，不阻断周报主流程。
    p_weeks = info.get("weeks") if info else ([week] if week else None)
    chain = full_chain.finalize_after_import(db, weeks=p_weeks)
    print(f"导入后全链补跑 v{full_chain.CHAIN_VERSION}：" + "、".join(
        f"{s['name']}={'OK' if s['ok'] else 'FAIL'}" for s in chain["steps"]))
    if chain.get("errors"):
        print("[WARN] 全链补跑存在失败步骤（不阻断周报）：" + ", ".join(chain["errors"]))
    if chain.get("skipped"):
        print("[WARN] 全链补跑已跳过：" + chain["skipped"])

    m = metrics.collect(db, week)
    # 周报第七章：共性问题闭环台账（只读查询，不进 metrics 口径）
    try:
        problem_rows = problems.list_for_report(db, m["week"])
    except Exception:
        problem_rows = None
    # 全周期全貌：唯一实现 overall.collect，失败不阻断周报（与根因/台账同样降级）；
    # 拿不到时模板输出「全貌暂缺」提示块，不静默留一章空数据。
    try:
        from services.complaint import overall as complaint_overall
        ov = complaint_overall.collect(db)
    except Exception as e:
        print(f"[WARN] 全貌聚合异常，周报将标注全貌暂缺: {e}")
        ov = None
    # 周报第四章「压降指引」与看板 AI 批量卡同源（2026-12-08）：
    # 旧根因簇口径近月覆盖不足（W49 仅 4 单有根因）恒空，改注入 batch_real_problem 结果。
    # 失败降级空表，不阻断周报（与根因/台账/全貌同样降级）。
    try:
        from services.complaint.batch_real_problem import batch_real_problems, batch_summary
        rp_batch = batch_real_problems(db, m["week"], min_cnt=C.RC_BATCH_WEEK_MIN, limit=1000)
        rp_summary = batch_summary(db, m["week"], min_cnt=C.RC_BATCH_WEEK_MIN)
    except Exception as e:  # noqa: BLE001
        print(f"[WARN] AI 批量聚合异常，周报压降指引将为空表: {e}")
        rp_batch, rp_summary = [], {}
    html_path = report.write_report(m, problems=problem_rows, overall=ov,
                                    rp_batch=rp_batch, rp_summary=rp_summary)
    print(f"报告已生成：{html_path}")

    pdf_path = html_path.with_suffix(".pdf")
    if pdf:
        export_pdf(html_path, pdf_path)
    return {"week": m["week"], "total": m["total"], "html": str(html_path),
            "pdf": str(pdf_path) if pdf else "", "ingest": info}
