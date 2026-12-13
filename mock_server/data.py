"""Deterministic synthetic plant. No production records or endpoint addresses."""

from datetime import datetime, timedelta
from functools import lru_cache

from backend.app.core.config import now

LINES = {
    "Demo-1": "9001",
    "Demo-3": "9003",
    "Demo-2": "9002",
    "Demo-4": "9004",
    "Offline-1": "9099",
}
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


def shift_at(t):
    left = t.replace(hour=7, minute=0, second=0)
    if t < left:
        left -= DAY
    i = int((t - left) // (8 * HOUR))
    return {
        "opensAt": (left + 8 * i * HOUR).isoformat(),
        "closesAt": (left + 8 * (i + 1) * HOUR).isoformat(),
        "teamCode": "ABC"[i],
    }


def snapshot(t, no):
    start = datetime.fromisoformat(shift_at(t)["opensAt"])
    h = (t - start).total_seconds() / 3600
    if no == "9002" and t.hour == 10:
        return {}
    return {
        "actual": int(h * 120) + int(h) % 3 * 8
        if not (no == "9002" and t.hour == 12)
        else 1,
        "target": int(h * 130),
        "baseline": int(h * 150),
        "variant": "P2" if no == "9002" and t.hour == 13 else "P1",
    }


@lru_cache(maxsize=12)
def samples(day):
    rows = {}

    def put(t, **kw):
        rows.setdefault(t, []).append(kw)

    for ix, (line, no) in enumerate(list(LINES.items())[:3]):
        base = {
            "WorkLine": line,
            "WorkDate": day.isoformat(),
            "BU": "BU" + str(1 + ix % 2),
            "SiteName": "Demo",
        }
        if not (ix == 1 and day.day % 4 == 0):
            put(
                "DemoEfficiency",
                **base,
                ObservedOee=72 + ((day.toordinal() + ix * 5) % 18),
                GoalOee=85,
                UpdatedAt=(day + DAY).isoformat(),
            )
        for i, shift in enumerate("ABC"):
            start = day + (7 + 8 * i) * HOUR
            report = dict(
                **base,
                TeamKey=shift,
                TeamLabel=["早班", "中班", "晚班"][i],
                ReportKey=f"{no}-{day.date()}-{shift}",
                TeamStart=start.isoformat(),
                TeamEnd=(start + 8 * HOUR).isoformat(),
            )
            for v, good in [
                (1, 100),
                (2, 9980 if not i and not ix else 8000 + day.day * 10 + i * 100 + ix),
            ]:
                put(
                    "DemoReports",
                    **report,
                    UpdatedAt=(start + v * HOUR).isoformat(),
                    Revision=v,
                    AcceptedCount=good,
                )
            event = dict(
                **base,
                TeamKey=shift,
                TeamLabel=report["TeamLabel"],
                CellCode=f"ST{i + 1}",
                OperationGroup="压装",
                Sku="PN1",
            )
            put(
                "DemoStops",
                **event,
                StopType=["技术损失", "换型损失", "计划停机"][i],
                StopGroup="工装",
                LostDuration=10 + ix + day.day % 5 + i * 6,
                StopDetail=["定位偏差", "工装切换", "维护"][i],
                StopNotes="重新校准" if not i else "",
                StopReason="夹具偏移" if not i else "",
            )
            if i == 0 or i == 1 and ix == 2:
                put(
                    "DemoAlerts",
                    **event,
                    AlertKey=f"RL-{no}-{i}",
                    AlertDetail="压力超差",
                    BadUnits=7,
                    AlarmThreshold=5,
                    HoldThreshold=6,
                    HeldCount=8,
                    ActionNotes="隔离并复测",
                    AssignedTo="模拟责任人" + str(ix + 1),
                    DueAt=(day + 2 * DAY).isoformat(),
                    ActionState="处理中",
                )
        put(
            "DemoCycles",
            CycleLineKey="CT-" + no,
            CycleDay=day.isoformat(),
            CT=12 + ix + day.day % 4,
        )
        if day.day == 1:
            put("DemoMonthlyUse", Month=day.isoformat(), LineKey=no, UTabs=78 + ix)
        for h in range(24):
            t = day + h * HOUR
            put(
                "DemoCycleSamples",
                MeasuredAt=t.isoformat(),
                LineKey=no,
                CT=12 + ix + h % 4,
            )
            put(
                "DemoHourlyCycles",
                Hour=t.isoformat(),
                LineKey=no,
                CT=12 + ix + h % 4,
            )
        for j in range(10):
            stamp = (day + j * HOUR).isoformat() + "Z"
            product = f"ID-{no}-{day.date()}-{j:02}"
            common = {
                "SerialKey": product,
                "LineKey": no,
                "StationKey": "10" if j < 5 else "20",
                "MeasuredAt": stamp,
                "ReceivedAt": stamp,
                "VariantKey": "P1",
                "StepTitle": "Press",
            }
            head = day.toordinal() * 10000 + ix * 100 + j
            put("DemoRuns", **common, Id=head, StepCode="700001", Result=int(j != 9))
            item = dict(**common, RunKey=head)
            put(
                "DemoParts",
                **item,
                PartKey="DMC-001" if not ix else "DMC-" + no,
                Batch="MOCK",
            )
            for k, name in enumerate(
                ["Pressure", "Force", "Torque", "Speed", "Current"]
            ):
                value = round(10 + k * 2 + (j * 3 % 7) / 10, 3)
                if k < 3:
                    put(
                        "DemoMeasurements",
                        **item,
                        Name=name,
                        Value=str(value),
                        SpecLow=str(9 + 2 * k),
                        SpecHigh=str(11 + 2 * k),
                        Result="OK",
                    )
                else:
                    put(
                        "DemoReadings",
                        **item,
                        Name=name,
                        Value="N/A" if ix == 1 and j == 0 and k == 3 else str(value),
                    )
            if ix == 1 and j == 0:
                retest = rows["DemoMeasurements"][-3].copy()
                retest.update(
                    MeasuredAt=(day + timedelta(minutes=1)).isoformat() + "Z",
                    Value="10.2",
                )
                put("DemoMeasurements", **retest)
    return rows


def boards():
    return [
        {
            "MeterKey": str(100 + i),
            "AreaLabel": line,
            "BU": "BU" + str(j % 2 + 1),
            "DepartmentKey": "CC" + str(j),
            "ScaleFactor": ratio,
        }
        for i, (j, line, ratio) in enumerate(
            [
                (0, "Demo-1", "60"),
                (0, "Demo-1", "2"),
                (1, "Demo-3", "1"),
                (2, "Demo-2", "0"),
                (3, "Demo-4", "invalid"),
            ]
        )
    ]


def readings(day, gas):
    for i, b in enumerate(boards()):
        for h in range(24):
            if i == 2 and h == 11:
                continue
            for minute in (0, 59):
                yield {
                    "MeterKey": b["MeterKey"],
                    "Channel": "gas" if gas else "electric",
                    "Date": day.isoformat(),
                    "Time": f"{h:02}:{minute:02}:00",
                    "Value": h * 50
                    + (i + h % 5 + day.day % 3 + 1) * (1 if gas else 2) * bool(minute),
                    "Status": "1",
                }


def dates():
    today = now().replace(hour=0, minute=0, second=0)
    return [today - i * DAY for i in range(35)] + [
        datetime(2026, 10, 9),
        datetime(2026, 12, 12),
    ]
