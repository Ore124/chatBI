from datetime import timedelta
from decimal import Decimal, InvalidOperation


def _reading(snapshot):
    status = str(snapshot.get("status", "")).split()
    product = snapshot.get("variant")
    if not status or status[0] != "200" or not isinstance(product, str) or not product.strip():
        return None
    try:
        quantity = Decimal(str(snapshot.get("actual")))
    except InvalidOperation:
        return None
    if not quantity.is_finite() or quantity < 0 or quantity != quantity.to_integral_value():
        return None
    return int(quantity), product.strip()


def _plan(start, end, windows):
    buckets = []
    left = start
    while left < end:
        right = min(left.replace(minute=0, second=0) + timedelta(hours=1), end)
        parts = []
        cursor = left
        for shift_start, shift_end in windows:
            part_start, part_end = max(left, shift_start), min(right, shift_end)
            if part_start >= part_end:
                continue
            if part_start != cursor:
                break
            sample_end = part_end - timedelta(seconds=1) if part_end == shift_end else part_end
            if sample_end <= part_start:
                break
            parts.append((part_start.isoformat(), sample_end.isoformat()))
            cursor = part_end
        buckets.append((left.isoformat(), right.isoformat(), parts if cursor == right else []))
        left = right
    return buckets


def _difference(parts, samples):
    if not parts:
        return None, "班次窗口未核实"
    total = 0
    for start, end in parts:
        before, after = samples.get(start), samples.get(end)
        if before is None or after is None:
            return None, "端点快照缺失或响应无效"
        if before[1] != after[1]:
            return None, "端点型号不同"
        if after[0] < before[0]:
            return None, "累计值回退"
        total += after[0] - before[0]
    return total, "ok"
