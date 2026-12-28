"""客诉重读聚合的进程内短 TTL 缓存（唯一实现，2026-12-28）。

只缓存纯读结果（/overall、/metrics），不改变任何统计口径：
- 缓存键 = (接口名, 参数, 数据指纹)；指纹取 pmwb_complaint_ticket 的
  COUNT / MAX(updated_at) / MAX(import_batch)。导入、补跑、人工校正使数据
  变化时指纹立即改变，缓存随之失效；
- 60 秒 TTL 兜底，防止跨表或库外变更被漏检；
- 不上磁盘、不新增表、不影响直接调用 service 层的回归测试。
"""
from __future__ import annotations

from time import monotonic
from typing import Any, Callable, Dict, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

_TTL_SECONDS = 60.0
_MAX_ENTRIES = 8
_CACHE: Dict[Tuple[Any, ...], Tuple[float, Any]] = {}


def _fingerprint(db: Session) -> Tuple[Any, ...]:
    row = db.execute(text("""
        SELECT COUNT(*), MAX(updated_at), MAX(import_batch)
        FROM pmwb_complaint_ticket
    """)).first()
    return (int(row[0] or 0), str(row[1] or ""), str(row[2] or ""))


def cached(db: Session, key: Any, builder: Callable[[], Any]) -> Any:
    """命中指纹缓存则直接返回，否则计算并缓存；builder 异常不缓存。"""
    now = monotonic()
    ck = (key, _fingerprint(db))
    hit = _CACHE.get(ck)
    if hit and hit[0] > now:
        return hit[1]
    for k in [k for k, (exp, _) in _CACHE.items() if exp <= now]:
        _CACHE.pop(k, None)
    value = builder()
    if len(_CACHE) >= _MAX_ENTRIES:
        _CACHE.pop(min(_CACHE, key=lambda k: _CACHE[k][0]), None)
    _CACHE[ck] = (now + _TTL_SECONDS, value)
    return value
